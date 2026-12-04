/* TỆP SINH RA — ĐỪNG SỬA TAY. Mã nguồn ở dashboard/src/*.js; sửa ở đó rồi
   chạy: python -m scripts.dong_goi_dashboard */
/* ---------------- sổ điểm gắn tab (GAN_TAB) ----------------
 *
 * Tệp ĐẦU TIÊN của app.js, cố ý chỉ có một dòng mã: mô-đun nào nằm ở tệp
 * sau cũng đăng ký được NGAY LÚC TẢI, không phụ thuộc thứ tự tên tệp.
 *
 *   window.GAN_TAB["ns-nhan-vien"] = (o, ctx) => { o.innerHTML = "…"; };
 *
 * Hợp đồng (01b-dieu-huong.js thực hiện):
 *   · Khoá là id của tab (cc-*, ai-*, ns-*, ht-*, cv-*) hoặc của một khe gắn
 *     bên trong tab (`data-gan="ai-co-ban-nha-cung-cap"`).
 *   · Hàm được gọi MỘT lần, lần đầu tab hiện ra, với một <div> mới làm chỗ
 *     vẽ và `ctx = { id, api, toast, esc, quyen }`.
 *   · Khi đã gắn, phần `.tab__goc` (nội dung mặc định) bị ẩn — các khối
 *     nằm ngoài `.tab__goc` thì ở lại. Mỗi lần tab hiện lại, khe phát sự
 *     kiện `tab:hien` để mô-đun tự làm mới nếu muốn.
 *   · Hàm ném lỗi thì nội dung mặc định hiện lại và người dùng được báo:
 *     một mô-đun hỏng không được biến cả tab thành trang trắng im lặng.
 */
window.GAN_TAB = window.GAN_TAB || {};
/* Trạm điều độ — logic giao diện. Không framework, không build step. */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

const state = { view: "hoithoai", tab: {}, convFilter: "all", orderFilter: "all", khoFilter: "all", openConv: null, openContact: null, contactQuery: "", timer: null };
let inboxRefreshTimer = null;

/* ---------------- tiện ích ---------------- */

async function api(path, options = {}) {
  const res = await fetch("/api" + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });

  /* 401 KHÁC mọi lỗi khác, và phải xử lý riêng.
   *
   * Ở contact center người trực mở tab suốt ca, nên phiên hết hạn là chuyện
   * CHẮC CHẮN xảy ra — hết hạn thật, hoặc máy chủ khởi động lại.
   *
   * Trước đây không có nhánh này. Hệ quả: mọi panel hiện chữ "Unauthorized"
   * (tiếng Anh, giữa giao diện tiếng Việt), vòng làm mới 6 giây vẫn chạy nên
   * toast lỗi bắn lại mỗi 6 giây mãi mãi, và không chỗ nào bảo người dùng
   * đăng nhập lại — màn đăng nhập vẫn ẩn. Họ nhìn một dashboard chết trong
   * khi khách vẫn đang nhắn tới.
   */
  /* Riêng lời gọi ĐĂNG NHẬP: 401 ở đó không có nghĩa "phiên hết hạn" mà là
   * "cần mã 2FA" / "mã sai" / "sai mật khẩu" — máy chủ trả cả ba bằng 401,
   * kèm nội dung khác nhau. Đi nhánh hết phiên ở đây thì nội dung bị vứt
   * trước khi đọc: ô mã 2FA không bao giờ hiện, ai bật 2FA là tự khoá mình
   * ra ngoài, và người gõ sai mật khẩu được bảo "phiên đã hết hạn". Nên
   * 401 của /dang-nhap rơi xuống nhánh lỗi thường bên dưới, nơi JSON lỗi
   * được đọc và gắn vào `chi_tiet`. */
  if (res.status === 401 && path !== "/dang-nhap") {
    state.toiQuyen = null;
    state.toiId = null;
    $("#cong")?.classList.remove("is-off");
    // Dừng vòng làm mới: không dừng thì cứ 6 giây một toast lỗi, và mỗi
    // lần là một request vô ích tới máy chủ.
    if (state.timer) { clearInterval(state.timer); state.timer = null; }
    // Và đóng luồng SSE: EventSource tự nối lại mãi sau 401, mỗi lần nối
    // lại kéo theo một lượt loadOverview -> đo được 25 lần 401 liên tiếp
    // vào /api/overview từ một tab đã hết phiên. Không nguy hiểm, nhưng là
    // một tab chết cứ gõ cửa máy chủ vài giây một lần, mãi mãi.
    if (state.stream) { state.stream.close(); state.stream = null; }
    const err401 = new Error("Phiên đăng nhập đã hết hạn — đăng nhập lại để tiếp tục");
    err401.ma = 401;
    throw err401;
  }

  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* giữ nguyên */ }
    // 429 của Phòng thử trả detail là object ({ly_do, ...}), không phải chuỗi.
    // Error() ép mọi message thành chuỗi bằng String() — không xử lý riêng thì
    // toast hiện "[object Object]", người dùng không biết vì sao bị chặn.
    // Object có `detail` lồng (409 bản nháp, 422 mẫu trả lời nhanh: {cum,
    // detail}) — lấy câu chữ, không hiện chuỗi JSON cho người trực.
    const err = new Error(typeof detail === "string" ? detail
      : (detail && (detail.thong_diep || detail.ly_do || detail.detail)) || JSON.stringify(detail));
    /* Giữ nguyên `detail` dạng object cho nơi gọi cần rẽ nhánh theo nội
     * dung lỗi, không phải theo chuỗi chữ. Đọc lỗi bằng cách so chuỗi tiếng
     * Việt là thứ hỏng ngay lần đầu ai đó sửa lại câu thông báo. */
    err.chi_tiet = detail;
    err.ma = res.status;
    throw err;
  }
  return res.status === 204 ? null : res.json();
}

/* Gán lại danh sách <option> cho một <select> mà KHÔNG làm mất lựa chọn.
 *
 * Vòng làm mới 6 giây dựng lại option của các ô chọn (đội, nhân viên, kênh,
 * khách để gộp). Gán `innerHTML` trần thì ô nhảy về option đầu: người vận
 * hành chọn "Đội Zalo" + "Lan", đứng đọc lại vài giây, bấm Thêm — và người
 * ĐẦU danh sách vào đội ĐẦU danh sách. Không lỗi, không toast, chỉ là dữ
 * liệu sai lặng lẽ.
 *
 * Danh sách không đổi thì không đụng gì cả (ô đang mở dở không bị đóng);
 * đổi thì gán lại rồi trả giá trị cũ nếu nó vẫn còn trong danh sách mới. */
function ganLuaChon(sel, html) {
  if (!sel) return;
  if (sel._nguonLuaChon === html) return;
  const cu = sel.value;
  sel.innerHTML = html;
  sel._nguonLuaChon = html;
  if ([...sel.options].some((o) => o.value === cu)) sel.value = cu;
}

function hanDoc(iso) {
  /* HẠN nằm ở TƯƠNG LAI, còn `clock()` chỉ biết diễn đạt quá khứ: một hạn
     sáu giờ nữa rơi vào nhánh `diff < 60` và hiện ra "vừa xong".

     "Hạn vừa xong" là câu vô nghĩa, và tệ hơn là nó nghe như việc đã kết
     thúc — đúng ngược với ý. */
  const d = new Date(iso);
  const con = (d - Date.now()) / 1000;
  if (con < 0) return clock(iso);              // đã qua: "3 ngày", "08-09"
  if (con < 3600) return "trong " + Math.max(1, Math.floor(con / 60)) + " phút";
  if (con < 86400) return "trong " + Math.floor(con / 3600) + " giờ";
  if (con < 7 * 86400) return "trong " + Math.floor(con / 86400) + " ngày";
  return d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
}

function ngayTu(iso) {
  /* Số NGÀY tính tới nay. Trả số nguyên, không "khoảng 2 tháng": ô chỉ số
     cần một con số so sánh được giữa các lần nhìn, không cần một câu văn. */
  const ms = Date.now() - new Date(iso).getTime();
  return Math.max(0, Math.floor(ms / 86400000));
}

function toast(message, bad = false) {
  const el = $("#toast");
  el.textContent = message;
  el.classList.toggle("toast--bad", bad);
  el.classList.add("is-on");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("is-on"), 3200);
}

const usd = (n) => (n == null ? "—" : "$" + Number(n).toFixed(4));
const pct = (n) => (n == null ? "—" : Math.round(n * 100) + "%");

function clock(iso) {
  const d = new Date(iso);
  const diff = (Date.now() - d) / 1000;
  if (diff < 60) return "vừa xong";
  if (diff < 3600) return Math.floor(diff / 60) + " phút";
  if (diff < 86400) return Math.floor(diff / 3600) + " giờ";
  return d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
}

const hhmm = (iso) =>
  new Date(iso).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });

// Thoát cả `'` dù mọi thuộc tính trong file này đều dùng nháy kép. Lý do là
// người sửa sau: đổi một chỗ sang nháy đơn là chuyện vô hại ở mọi dự án
// khác, và ở đây nó lặng lẽ mở đường cho XSS. Tên khách và nội dung tin đến
// thẳng từ nhà cung cấp — người lạ gõ gì vào cũng được.
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* Trạng thái -> lớp màu tín hiệu. Một chỗ duy nhất định nghĩa ánh xạ này. */
const SIGNAL = { auto: "auto", assist: "assist", escalated: "halt", closed: "plain" };
const SIGNAL_LABEL = {
  auto: "Tự xử lý", assist: "Chờ duyệt", escalated: "Đã chuyển", closed: "Đã đóng",
};

/* ---------------- điều hướng ----------------
   doiMan(), nhóm "Cài đặt & Quản trị" và tab nằm ở 01b-dieu-huong.js. */

/* ---------------- sáng / tối ---------------- */

$("#themetoggle").addEventListener("click", () => {
  const next =
    document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  localStorage.setItem("theme", next);
});

/* ---------------- công tắc vận hành ---------------- */

if (!window._slaTipDocBound) {
  window._slaTipDocBound = true;
  const dongHetTip = (tru = null) => {
    document.querySelectorAll(".sla-tip-boc.is-open").forEach((b) => {
      if (b !== tru) {
        b.classList.remove("is-open");
        b.querySelector("[data-sla-tip]")?.setAttribute("aria-expanded", "false");
      }
    });
  };
  document.addEventListener("click", (ev) => {
    const nut = ev.target.closest("[data-sla-tip]");
    if (nut) {
      ev.preventDefault();
      const boc = nut.closest(".sla-tip-boc");
      const dangMo = boc.classList.contains("is-open");
      dongHetTip(boc);
      boc.classList.toggle("is-open", !dangMo);
      nut.setAttribute("aria-expanded", dangMo ? "false" : "true");
      return;
    }
    if (!ev.target.closest(".sla-tip-boc")) dongHetTip();
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      dongHetTip();
      if (document.activeElement && document.activeElement.matches("[data-sla-tip]")) {
        document.activeElement.blur();
      }
    }
  });
}

function coQuyenDieuKhienAi() {
  return !state.toiQuyen || state.toiQuyen.has("agent.dieu_khien");
}

function datLoiRuntimeUi(msg) {
  const tt = $("#aiBatTrangThai");
  if (!tt) return;
  tt.textContent = msg || "";
  tt.hidden = !msg;
}

$("#killswitch").addEventListener("click", async () => {
  const sw = $("#killswitch");
  if (sw.disabled) return;
  const off = sw.classList.contains("is-off");
  try {
    applyRuntime(await api("/runtime", {
      method: "POST", body: JSON.stringify({ enabled: off }),
    }));
    datLoiRuntimeUi("");
    toast(off ? "AI xử lý hội thoại đã bật lại." : "AI xử lý hội thoại đã tắt. Lượt hội thoại mới chuyển cho người.");
  } catch (e) { toast(e.message, true); }
});

$$(".modeswitch__opt").forEach((btn) =>
  btn.addEventListener("click", async () => {
    if (btn.disabled) return;
    datLoiRuntimeUi("");
    try {
      applyRuntime(await api("/runtime", {
        method: "POST", body: JSON.stringify({ mode: btn.dataset.mode }),
      }));
      toast(btn.dataset.mode === "auto"
        ? "Chuyển sang Tự động. AI phản hồi và thực hiện hành động trong phạm vi được ủy quyền."
        : "Chuyển sang Gợi ý. AI soạn nháp và đề xuất hành động để nhân viên duyệt.");
    } catch (e) {
      if (state.runtime) applyRuntime(state.runtime);
      datLoiRuntimeUi("Lưu thất bại: " + e.message);
      toast(e.message, true);
    }
  })
);

function applyRuntime(rt) {
  state.runtime = rt;
  const duocSua = coQuyenDieuKhienAi();
  const sw = $("#killswitch");
  sw.classList.toggle("is-off", !rt.enabled);
  sw.disabled = !duocSua;
  $("#killswitch-label").textContent = rt.enabled ? "Đang chạy" : "Đã ngắt";
  $$(".modeswitch__opt").forEach((b) => {
    b.classList.toggle("is-on", b.dataset.mode === rt.mode);
    b.disabled = !rt.enabled || !duocSua;
  });
  const khungCheDo = $("#aiCheDoKhung");
  if (khungCheDo) khungCheDo.classList.toggle("is-disabled", !rt.enabled);
  const tamTat = $("#aiCheDoTamTat");
  if (tamTat) tamTat.hidden = !!rt.enabled;
  /* Công tắc AI ở tab Ủy quyền và đèn ngắt khẩn cấp ở thanh trên là
     HAI mặt của cùng `runtime.enabled` — vẽ cả hai từ một chỗ, nên không
     bao giờ một bên nói "đang chạy" khi bên kia nói "đã ngắt". */
  const bat = $("#aiBat");
  if (bat) {
    bat.checked = !!rt.enabled;
    bat.disabled = !duocSua;
    bat.setAttribute("aria-checked", rt.enabled ? "true" : "false");
    const nhan = $("#aiBatNhan");
    if (nhan) nhan.textContent = "AI xử lý hội thoại";
  }
  if (typeof window.capNhatQuyenHieuLuc === "function") {
    window.capNhatQuyenHieuLuc();
  }
}

$("#aiBat")?.addEventListener("change", async (e) => {
  const bat = e.target.checked;
  e.target.disabled = true;
  datLoiRuntimeUi("");
  try {
    applyRuntime(await api("/runtime", {
      method: "POST", body: JSON.stringify({ enabled: bat }),
    }));
    toast(bat ? "AI xử lý hội thoại đã bật cho các kênh được cấu hình."
      : "AI xử lý hội thoại đã tắt. Lượt hội thoại mới chuyển cho nhân viên.");
  } catch (err) {
    // Máy chủ từ chối (thiếu quyền agent.dieu_khien…): trả công tắc về
    // đúng trạng thái đang chạy, không để nó nói dối.
    e.target.checked = !bat;
    e.target.setAttribute("aria-checked", !bat ? "true" : "false");
    datLoiRuntimeUi("Lưu thất bại: " + err.message);
    toast(err.message, true);
  } finally {
    e.target.disabled = !coQuyenDieuKhienAi();
  }
});

/* ---------------- băng ca trực (signature) ---------------- */

function drawTape(tape) {
  const strip = $("#tape");
  if (!strip) return;
  const SLOTS = 72;
  const pad = Math.max(0, SLOTS - tape.length);
  strip.innerHTML =
    Array.from({ length: pad }, () => '<span class="tick tick--empty" style="height:6px"></span>').join("") +
    tape.map((t) => {
      const sig = SIGNAL[t.status] || "empty";
      const h = Math.min(30, 8 + (t.messages || 1) * 3);
      const title = `${t.customer || "Khách"} · ${SIGNAL_LABEL[t.status] || t.status} · ` +
        `${t.messages} tin · ${usd(t.cost)} · ${hhmm(t.at)}`;
      return `<button type="button" class="tick tick--${sig}" style="height:${h}px" ` +
        `title="${esc(title)}" data-conv="${t.id}" aria-label="${esc(title)}"></button>`;
    }).join("");

  strip.onclick = (ev) => {
    const id = ev.target.closest("[data-conv]")?.dataset.conv;
    if (!id) return;
    state.openConv = id;
    doiMan("hoithoai");
  };

  $("#tape-now").textContent = tape.length
    ? `${tape.length} hội thoại gần nhất · mới nhất ${hhmm(tape[tape.length - 1].at)}`
    : "chưa có hội thoại nào";
}

/* ---------------- ca trực ---------------- */

function cell(label, value, unit, ratio, tone) {
  const w = ratio == null ? 0 : Math.max(2, Math.min(100, ratio * 100));
  return `<div class="readout__cell">
    <span class="readout__label">${esc(label)}</span>
    <span class="readout__line">
      <span class="readout__value">${esc(value)}</span>
      <span class="readout__unit">${esc(unit || "")}</span>
    </span>
    <span class="readout__bar"><span class="readout__fill readout__fill--${tone}" style="width:${w}%"></span></span>
  </div>`;
}

/* ---------------- điều hướng: thanh bên, nhóm Cài đặt, tab ----------------
 *
 * Cây menu theo phiếu việc của chủ dự án (20.11.2026): sáu màn nghiệp vụ,
 * rồi một nhóm "Cài đặt & Quản trị" bốn màn con, mỗi màn con chia tab.
 * Một tab là `<section class="tabpanel" id="…">` nằm thẳng trong `.view`;
 * id tab cũng là khoá điểm gắn trong `window.GAN_TAB` (00-gan-tab.js).
 */

/* Tên màn CŨ -> tab mới. Thông báo trên máy, nút "Cấu hình" ở màn Hệ thống
 * (`di_toi_man` do máy chủ trả) và mã cũ vẫn gọi doiMan("ca"),
 * doiMan("ketnoi")… — đổi tên mà không giữ bảng này thì mỗi lời gọi cũ là
 * một nút bấm không đi đâu, và không có gì báo lỗi. */
const MAN_CU = {
  ca: "cv-ca-truc",
  ketnoi: "cc-ket-noi",
  cauhinh: "ai-co-ban",
  trithuc: "ai-tri-thuc",
  kynang: "ai-ky-nang",
  phongthu: "ai-phong-thu",
  nhatky: "ht-nhat-ky",
};

/* Quyền để THẤY một tab — đủ MỘT quyền trong danh sách là thấy. Chỉ để
 * không mời người ta vào một màn toàn lỗi 403; chốt thật là `can_quyen`
 * ở máy chủ (agent/core/quyen.py), giấu ở đây không bảo vệ được gì. */
const QUYEN_TAB = {
  "cv-ca-truc": ["cong_viec.doc"],
  "cv-danh-sach": ["cong_viec.doc"],
  "cc-nhan": ["cau_hinh.doc"],
  "cc-tu-dong": ["tra_loi_nhanh.sua", "dinh_tuyen.doc"],
  "cc-ket-noi": ["kenh.doc", "tich_hop.doc", "cau_hinh.doc"],
  "cc-sla": ["dinh_tuyen.doc"],
  "cc-dieu-phoi": ["dinh_tuyen.doc"],
  "ai-co-ban": ["agent.doc", "cau_hinh.doc"],
  "ai-tri-thuc": ["cau_hinh.doc"],
  "ai-ky-nang": ["ky_nang.doc"],
  "ai-chinh-sach": ["cau_hinh.doc"],
  "ai-phong-thu": ["phong_thu.dung"],
  "ns-nhan-vien": ["nguoi_dung.doc"],
  "ns-vai-tro": ["nguoi_dung.doc"],
  "ns-lich-su": ["nguoi_dung.doc"],
  // Lịch ca đọc /api/lich-ca (dinh_tuyen.doc): người chỉ quản lý nhân sự
  // mà không xem được định tuyến thì tab này chỉ là một trang trống.
  "ns-lich-ca": ["dinh_tuyen.doc"],
  "ht-suc-khoe": ["cau_hinh.doc", "nhat_ky.doc"],
  "ht-sao-luu": ["khach.pii", "cau_hinh.doc"],
  "ht-nhat-ky": ["nhat_ky.doc"],
};
const QUYEN_MAN = {
  hoithoai: ["hoi_thoai.doc"],
  khachhang: ["khach.doc"],
  donhang: ["don.doc"],
  kho: ["kho.doc"],        // quyền riêng từ 0058 (trước dùng don.doc)
  nhansu: ["nguoi_dung.doc"],
  sohieu: ["bao_cao.doc"],
};

function duocThay(ds) {
  // Chưa biết quyền (chưa đăng nhập xong) thì không giấu gì: giấu trước rồi
  // hiện sau là thanh bên nhảy múa ngay lần tải đầu.
  if (!state.toiQuyen || !ds) return true;
  return ds.some((q) => state.toiQuyen.has(q));
}

function cacTab(man) {
  const v = $(`.view[data-view="${man}"]`);
  return v ? [...v.children].filter((c) => c.classList.contains("tabpanel")) : [];
}

function manCuaTab(id) {
  const t = document.getElementById(id);
  return t && t.classList.contains("tabpanel") ? t.closest(".view")?.dataset.view || null : null;
}

const tabDuocThay = (id) => duocThay(QUYEN_TAB[id]);

/* Một quyền đơn lẻ — dùng trong vòng làm mới cho tab gộp nhiều nguồn. */
const coQuyen = (q) => duocThay([q]);

function manDuocThay(man) {
  const tabs = cacTab(man);
  if (tabs.length) return tabs.some((t) => tabDuocThay(t.id));
  return duocThay(QUYEN_MAN[man]);
}

/* Tab đang mở của một màn: tab nhớ lần trước nếu còn được thấy, không thì
 * tab ĐẦU TIÊN được thấy. */
function tabCuaMan(man) {
  const tabs = cacTab(man).filter((t) => tabDuocThay(t.id));
  if (!tabs.length) return null;
  const nho = state.tab[man];
  return tabs.some((t) => t.id === nho) ? nho : tabs[0].id;
}

/* Tab đang HIỆN trên màn hình. */
function tabDangHien(id) {
  const man = manCuaTab(id);
  return !!man && state.view === man && tabCuaMan(man) === id;
}

/* Có mô-đun nào gắn vào (và gắn thành công) khe này chưa. */
const GAN_LOI = new Set();
function daGan(id) {
  return typeof window.GAN_TAB[id] === "function" && !GAN_LOI.has(id);
}

/* Tab đang hiện VÀ đang dùng nội dung mặc định — điều kiện để vòng làm mới
 * nạp dữ liệu cho nó. Đã có mô-đun thay thế thì nội dung cũ bị ẩn, nạp vào
 * đó là kéo dữ liệu đổ vào chỗ không ai nhìn (test_vong_lam_moi_khong_keo_thua). */
function dangMo(id) {
  return tabDangHien(id) && !daGan(id);
}

/* Gắn mô-đun vào MỘT khe (tab hoặc `[data-gan]` bên trong tab), một lần. */
function ganKhe(o) {
  const id = o && o.dataset.gan;
  if (!id || o._daGan || GAN_LOI.has(id)) return;
  const fn = window.GAN_TAB[id];
  if (typeof fn !== "function") return;
  o._daGan = true;
  const goc = [...o.children].find((c) => c.classList.contains("tab__goc"));
  const cho = document.createElement("div");
  cho.className = "tab__gan";
  cho.dataset.ganVao = id;
  if (goc) { goc.hidden = true; goc.after(cho); } else { o.append(cho); }
  try {
    fn(cho, { id, api, toast, esc, quyen: state.toiQuyen || new Set() });
  } catch (e) {
    /* Hỏng thì phải có người biết, và màn không được trắng: trả nội dung
       mặc định, báo bằng toast, ghi console cho người sửa. */
    GAN_LOI.add(id);
    cho.remove();
    if (goc) goc.hidden = false;
    console.error(`GAN_TAB["${id}"] hỏng:`, e);
    toast(`Mô-đun "${id}" lỗi khi mở — đang hiện nội dung mặc định.`, true);
  }
}

/* Gọi ở MỖI nhịp làm mới: mô-đun đăng ký muộn (sau lần đầu tab hiện) vẫn
 * được gắn, không bắt người dùng chuyển tab đi rồi quay lại. ganKhe() tự
 * bỏ qua khe đã gắn, nên gọi lặp không tốn gì. */
function ganTabDangHien() {
  const id = tabCuaMan(state.view);
  const o = id && document.getElementById(id);
  if (!o) return;
  ganKhe(o);
  $$("[data-gan]", o).forEach(ganKhe);
}

function veTab(man) {
  const id = tabCuaMan(man);
  const v = $(`.view[data-view="${man}"]`);
  if (!v || !id) return;
  state.tab[man] = id;
  $$(".tabbar__nut", v).forEach((b) => {
    const on = b.dataset.tab === id;
    b.hidden = !tabDuocThay(b.dataset.tab);
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
    b.tabIndex = on ? 0 : -1;
  });
  cacTab(man).forEach((t) => { t.hidden = t.id !== id; });
  const o = document.getElementById(id);
  ganKhe(o);
  $$("[data-gan]", o).forEach(ganKhe);
  o.dispatchEvent(new CustomEvent("tab:hien", { detail: { id } }));
  $$(".tab__gan", o).forEach((g) =>
    g.dispatchEvent(new CustomEvent("tab:hien", { detail: { id: g.dataset.ganVao } })));
}

/* MỘT chỗ đổi màn. `ten` là tên màn, tên màn cũ, hoặc id một tab. Trước
   đây logic này bị chép lại ở `moManKetNoi`, và mỗi bản chép là một chỗ có
   thể quên cập nhật khi thanh điều hướng đổi. `lamMoi = false` chỉ dành
   cho lúc dựng menu theo quyền: vòng làm mới đầu tiên chạy ngay sau đó. */
function doiMan(ten, tab, lamMoi = true, tuyChon = {}) {
  ten = MAN_CU[ten] || ten;
  if (manCuaTab(ten)) { tab = ten; ten = manCuaTab(ten); }
  if (state.toiQuyen) {
    if (tab && !tabDuocThay(tab)) {
      if (!manDuocThay(ten)) {
        toast("Bạn không có quyền truy cập chức năng này.", true);
        return false;
      }
      tab = null;
    } else if (!manDuocThay(ten)) {
      toast("Bạn không có quyền truy cập chức năng này.", true);
      return false;
    }
  }
  state.view = ten;
  if (ten !== "hoithoai" && typeof donTaoKiemTraChuyenHoiThoai === "function") {
    donTaoKiemTraChuyenHoiThoai(null);
  }
  if (tab) state.tab[ten] = tab;
  $$(".rail__item").forEach((b) => b.classList.toggle("is-active", b.dataset.view === ten));
  $$(".view").forEach((v) => v.classList.toggle("is-active", v.dataset.view === ten));
  veTab(ten);
  if ($(`#railCaiDatCon [data-view="${ten}"]`)) moNhomCaiDat(true);
  dongMenuDiDong();
  const cheDo = (tuyChon && tuyChon.lichSu) || (lamMoi ? "push" : "none");
  if (typeof _dongBoUrl === "function" && typeof window !== "undefined") _dongBoUrl(cheDo);
  if (lamMoi) refresh();
  return true;
}

$$(".rail__item").forEach((btn) =>
  btn.addEventListener("click", () => {
    if (btn.dataset.view === "hoithoai") {
      state.mobileViewingChat = false;
      $(".convo")?.classList.remove("is-chat-active");
    }
    doiMan(btn.dataset.view);
  })
);

/* Nối nút tab với khung tab cho trình đọc màn hình (aria-labelledby). Dựng
   ở đây thay vì viết tay trong index.html: id nút suy ra từ id tab, nên đổi
   id tab không thể để lại một nhãn trỏ vào hư không. */
$$(".tabbar__nut").forEach((b) => {
  b.id = `${b.dataset.tab}-nut`;
  document.getElementById(b.dataset.tab)?.setAttribute("aria-labelledby", b.id);
});

/* Bấm tab, hoặc mũi tên trái/phải khi đang đứng trên thanh tab (mẫu tablist
   của WAI-ARIA — người dùng bàn phím không phải Tab qua từng nút). */
$$(".tabbar").forEach((bar) => {
  bar.addEventListener("click", (e) => {
    const b = e.target.closest(".tabbar__nut");
    if (b) doiMan(b.dataset.tab);
  });
  bar.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const nut = $$(".tabbar__nut", bar).filter((b) => !b.hidden);
    const i = nut.indexOf(document.activeElement);
    if (i < 0) return;
    const k = nut[(i + (e.key === "ArrowRight" ? 1 : nut.length - 1)) % nut.length];
    k.focus();
    doiMan(k.dataset.tab);
  });
});

/* ---- nhóm "Cài đặt & Quản trị" thu gọn được ---- */
function moNhomCaiDat(mo) {
  const con = $("#railCaiDatCon");
  if (!con) return;
  con.hidden = !mo;
  $("#railCaiDatNut").setAttribute("aria-expanded", mo ? "true" : "false");
  $("#railCaiDat").classList.toggle("is-mo", mo);
}
$("#railCaiDatNut")?.addEventListener("click", () =>
  moNhomCaiDat($("#railCaiDatCon").hidden));

/* ---- thanh bên ở khổ hẹp: ẩn hẳn, mở bằng nút ☰ ở thanh trên ---- */
function dongMenuDiDong() {
  $("#rail")?.classList.remove("is-mo");
  $("#railMo")?.setAttribute("aria-expanded", "false");
}
$("#railMo")?.addEventListener("click", () => {
  const mo = !$("#rail").classList.contains("is-mo");
  $("#rail").classList.toggle("is-mo", mo);
  $("#railMo").setAttribute("aria-expanded", mo ? "true" : "false");
});

/* Ẩn mục, tab, cả nhóm Cài đặt mà người này không có quyền. Gọi một lần
 * sau khi biết quyền (kiemPhien). Màn đang mở bị ẩn thì chuyển sang màn
 * đầu tiên còn thấy — không để người ta đứng trước một màn rỗng. */
function apDungQuyenMenu() {
  $$(".rail__item").forEach((b) => { b.hidden = !manDuocThay(b.dataset.view); });
  const nhom = $("#railCaiDat");
  if (nhom) nhom.hidden = !$$(".rail__item", nhom).some((b) => !b.hidden);
  $$(".tabbar__nut").forEach((b) => { b.hidden = !tabDuocThay(b.dataset.tab); });
  const docHt = coQuyen("hoi_thoai.doc");
  const ro = $("#readout");
  if (ro) ro.hidden = !docHt;
  const pnChuaGiao = $("#cvChuaGiaoPanel");
  if (pnChuaGiao) pnChuaGiao.hidden = !docHt;
  const pnSla = $("#cvSlaPanel");
  if (pnSla) pnSla.hidden = !docHt;
  const pnQueue = $("#queue")?.closest(".panel");
  if (pnQueue) pnQueue.hidden = !docHt;
  if (!manDuocThay(state.view)) {
    const dau = $$(".rail__item").find((b) => !b.hidden);
    if (dau) {
      doiMan(dau.dataset.view, undefined, false, { lichSu: _NAV.sanSang ? "replace" : "none" });
      return;
    }
  }
  veTab(state.view);
  if (state.runtime && typeof applyRuntime === "function") applyRuntime(state.runtime);
}

/* ---------------- Hash Routing & Browser History (BA-UX-02) ---------------- */

const _NAV = {
  sanSang: false,
  dangApDungHash: false,
  gopDepth: 0,
  hashes: [],
  idx: -1,
  hashHienTai: "",
  moChiTietSeq: 0,
};

function _coBrowserHistory() {
  return typeof window !== "undefined"
    && typeof location !== "undefined"
    && typeof history !== "undefined"
    && typeof history.pushState === "function";
}

function _daDangNhap() {
  const cong = $("#cong");
  const congMk = $("#congMk");
  return Boolean(
    state.toiQuyen
    && (!cong || cong.classList.contains("is-off"))
    && (!congMk || congMk.classList.contains("is-off"))
  );
}

function _manMacDinhHopLe() {
  const dau = $$(".rail__item").find((b) => !b.hidden && manDuocThay(b.dataset.view));
  if (dau) return dau.dataset.view;
  if (manDuocThay("hoithoai")) return "hoithoai";
  return $$(".rail__item").map((b) => b.dataset.view).find((m) => manDuocThay(m)) || "hoithoai";
}

function urlHashHienTai() {
  const ten = state.view || "hoithoai";
  let path = `#/${ten}`;
  if (ten === "kho") {
    const ktab = (typeof khoState !== "undefined" && khoState.tab === "bien_dong") ? "bien_dong" : "ton_kho";
    path = `#/kho/${ktab}`;
  } else if (cacTab(ten).length) {
    const tab = tabCuaMan(ten);
    if (tab) path = `#/${ten}/${tab}`;
  }
  const p = new URLSearchParams();
  if (ten === "hoithoai" && state.openConv) p.set("conv", String(state.openConv));
  if (ten === "khachhang" && state.openContact) p.set("contact", String(state.openContact));
  if (ten === "donhang" && typeof dhState !== "undefined" && dhState.openId) {
    p.set("order", String(dhState.openId));
    if (dhState.tab && dhState.tab !== "tong_quan") p.set("otab", String(dhState.tab));
  }
  if (ten === "congviec" && tabCuaMan("congviec") === "cv-danh-sach" && typeof cvx !== "undefined" && cvx.moId) {
    p.set("task", String(cvx.moId));
  }
  const qs = p.toString();
  return qs ? `${path}?${qs}` : path;
}

function _idHopLe(v) {
  if (!v) return "";
  const s = String(v).trim();
  return s && s.length <= 120 && !/\s/.test(s) ? s : "";
}

function _giaiMaHash(rawHash) {
  const raw = String(rawHash || "").trim();
  if (!raw || raw === "#" || raw === "#/") return { empty: true };
  if (!raw.startsWith("#")) return { invalid: true };
  const body = raw.slice(1);
  const qIdx = body.indexOf("?");
  const rawPath = (qIdx >= 0 ? body.slice(0, qIdx) : body).replace(/^\/+|\/+$/g, "");
  const rawQuery = qIdx >= 0 ? body.slice(qIdx + 1) : "";
  if (!rawPath) return { empty: true };

  const segs = rawPath.split("/").filter(Boolean);
  if (segs.length > 2) return { invalid: true };
  let seg0 = MAN_CU[segs[0]] || segs[0];
  let tab = segs[1] || "";
  if (manCuaTab(seg0)) {
    if (tab) return { invalid: true };
    tab = seg0;
    seg0 = manCuaTab(seg0);
  }
  if (!$(`.view[data-view="${seg0}"]`)) return { invalid: true };
  if (seg0 === "kho") {
    if (tab && tab !== "ton_kho" && tab !== "bien_dong") return { invalid: true };
  } else if (tab && manCuaTab(tab) !== seg0) {
    return { invalid: true };
  }

  const p = new URLSearchParams(rawQuery);
  const conv = _idHopLe(p.get("conv"));
  const contact = _idHopLe(p.get("contact"));
  const order = _idHopLe(p.get("order"));
  const otabRaw = p.get("otab") || "";
  const otab = ["tong_quan", "van_chuyen", "erp"].includes(otabRaw) ? otabRaw : "tong_quan";
  const task = _idHopLe(p.get("task"));
  if ((p.has("conv") && !conv) || (p.has("contact") && !contact)
    || (p.has("order") && !order) || (p.has("task") && !task)) {
    return { invalid: true };
  }
  return { view: seg0, tab, conv, contact, order, otab, task };
}

function _dongBoUrl(cheDo = "push") {
  if (!_coBrowserHistory() || !_NAV.sanSang || _NAV.dangApDungHash || _NAV.gopDepth > 0) return;
  if (!_daDangNhap() || cheDo === "none") return;
  const hash = urlHashHienTai();
  const targetUrl = location.pathname + location.search + hash;
  if (cheDo === "push") {
    if (hash === _NAV.hashHienTai && location.hash === hash) return;
    _NAV.hashes = _NAV.hashes.slice(0, _NAV.idx + 1);
    _NAV.idx += 1;
    _NAV.hashes[_NAV.idx] = hash;
    _NAV.hashHienTai = hash;
    history.pushState({ baUxNav: true, idx: _NAV.idx, hash }, "", targetUrl);
  } else {
    if (_NAV.idx < 0) _NAV.idx = 0;
    _NAV.hashes[_NAV.idx] = hash;
    _NAV.hashHienTai = hash;
    history.replaceState({ baUxNav: true, idx: _NAV.idx, hash }, "", targetUrl);
  }
}

async function _chayDieuHuongGop(fn) {
  _NAV.gopDepth += 1;
  try {
    return await fn();
  } finally {
    _NAV.gopDepth = Math.max(0, _NAV.gopDepth - 1);
    if (_NAV.gopDepth === 0) _dongBoUrl("push");
  }
}

function _dongNganHoacQuayLai(baseHash) {
  if (!_coBrowserHistory() || !_NAV.sanSang || _NAV.dangApDungHash || _NAV.gopDepth > 0) return;
  if (!_daDangNhap()) return;
  if (_NAV.idx > 0 && _NAV.hashes[_NAV.idx - 1] === baseHash) {
    history.back();
  } else {
    _dongBoUrl("replace");
  }
}

function _xoaChiTietKhongLichSu(truView, giuIds = {}) {
  if (truView !== "donhang" || !giuIds.order) {
    if (typeof dhDongNgan === "function") dhDongNgan({ lichSu: "none" });
  }
  if (truView !== "congviec" || !giuIds.task) {
    if (typeof cvxDongNgan === "function") cvxDongNgan({ lichSu: "none" });
  }
  if (truView !== "hoithoai" || !giuIds.conv) {
    state.openConv = null;
    state.mobileViewingChat = false;
    $(".convo")?.classList.remove("is-chat-active");
    $$("#convlist .row.is-on").forEach((r) => r.classList.remove("is-on"));
    const cd = $("#convdetail");
    if (cd) cd.innerHTML = '<p class="empty">Chọn một hội thoại ở cột bên trái để xem chi tiết.</p>';
  }
  if (truView !== "khachhang" || !giuIds.contact) {
    state.openContact = null;
    $$("#contactlist .row.is-on").forEach((r) => r.classList.remove("is-on"));
    const kd = $("#contactdetail");
    if (kd) kd.innerHTML = '<p class="empty">Chọn một khách hàng để xem danh tính đa kênh, hội thoại và consent.</p>';
  }
}

function _datLaiTrangThaiChiTietCho(r) {
  if (r.view === "hoithoai") {
    state.openConv = r.conv || null;
    state.mobileViewingChat = Boolean(r.conv);
    $(".convo")?.classList.toggle("is-chat-active", Boolean(r.conv));
    if (r.conv) state.cuonToiChiTiet = true;
  } else if (r.view === "khachhang") {
    state.openContact = r.contact || null;
  }
}

function _apDungHash(rawHash, tuSuKien = false) {
  if (!_daDangNhap()) {
    if (typeof _xoaDuLieuNhayCam === "function") _xoaDuLieuNhayCam();
    $("#cong")?.classList.remove("is-off");
    return false;
  }
  _NAV.dangApDungHash = true;
  const seq = ++_NAV.moChiTietSeq;
  try {
    const r = _giaiMaHash(rawHash);
    if (r.empty) {
      const mac = _manMacDinhHopLe();
      _xoaChiTietKhongLichSu(mac);
      doiMan(mac, undefined, tuSuKien, { lichSu: "none" });
      _NAV.dangApDungHash = false;
      _dongBoUrl("replace");
      return true;
    }
    if (r.invalid) {
      toast("Đường dẫn không hợp lệ — đã chuyển về màn hình chính.", true);
      const mac = _manMacDinhHopLe();
      _xoaChiTietKhongLichSu(mac);
      doiMan(mac, undefined, true, { lichSu: "none" });
      _NAV.dangApDungHash = false;
      _dongBoUrl("replace");
      return false;
    }
    if (!manDuocThay(r.view)) {
      toast("Bạn không có quyền truy cập chức năng này.", true);
      const mac = _manMacDinhHopLe();
      _xoaChiTietKhongLichSu(mac);
      doiMan(mac, undefined, true, { lichSu: "none" });
      _NAV.dangApDungHash = false;
      _dongBoUrl("replace");
      return false;
    }
    let tab = r.tab;
    if (tab && r.view !== "kho" && !tabDuocThay(tab)) {
      toast("Bạn không có quyền truy cập mục này.", true);
      tab = tabCuaMan(r.view);
    }

    _xoaChiTietKhongLichSu(r.view, r);
    _datLaiTrangThaiChiTietCho(r);

    if (r.view === "kho" && typeof khoChuyenTab === "function") {
      khoChuyenTab(tab || "ton_kho", { lichSu: "none", khongTai: !tuSuKien });
    }
    doiMan(r.view, r.view === "kho" ? undefined : (tab || undefined), tuSuKien, { lichSu: "none" });

    if (r.view === "donhang" && r.order && typeof dhTaiChiTiet === "function") {
      if (typeof dhState !== "undefined") dhState.tab = r.otab || "tong_quan";
      dhTaiChiTiet(r.order, true, { lichSu: "none" }).then(() => {
        if (seq !== _NAV.moChiTietSeq || state.view !== "donhang") return;
        if (typeof dhState !== "undefined" && dhState.openId === r.order && dhState.tab !== (r.otab || "tong_quan")) {
          dhState.tab = r.otab || "tong_quan";
          if (typeof dhVeChiTiet === "function") dhVeChiTiet();
        }
      });
    } else if (r.view === "congviec" && tabCuaMan("congviec") === "cv-danh-sach" && r.task) {
      if (typeof cvxTaiChiTiet === "function") {
        cvxTaiChiTiet(r.task, true, { lichSu: "none" });
      }
    }

    _NAV.dangApDungHash = false;
    _dongBoUrl("replace");
    return true;
  } finally {
    _NAV.dangApDungHash = false;
  }
}

function khoiPhucDieuHuongTuUrl() {
  if (!_coBrowserHistory() || !_daDangNhap()) return;
  _NAV.sanSang = true;
  const h = location.hash || "";
  if (!_NAV.hashes.length) {
    _NAV.idx = 0;
  }
  _apDungHash(h, false);
}

if (typeof window !== "undefined") {
  window.khoiPhucUrl = khoiPhucDieuHuongTuUrl;
}

function _tatLichSuKhiDangXuat() {
  _NAV.sanSang = false;
  _NAV.hashes = [];
  _NAV.idx = -1;
  _NAV.hashHienTai = "";
  _NAV.moChiTietSeq += 1;
}

if (_coBrowserHistory() && !window._baUxNavGan) {
  window._baUxNavGan = true;
  window.addEventListener("popstate", (ev) => {
    if (!_daDangNhap()) {
      if (typeof _xoaDuLieuNhayCam === "function") _xoaDuLieuNhayCam();
      $("#cong")?.classList.remove("is-off");
      return;
    }
    if (!_NAV.sanSang) return;
    const h = location.hash || "";
    if (ev.state && ev.state.baUxNav && typeof ev.state.idx === "number") {
      _NAV.idx = ev.state.idx;
      _NAV.hashes[_NAV.idx] = h;
    }
    if (h === _NAV.hashHienTai && h !== "") return;
    _apDungHash(h, true);
  });
  window.addEventListener("hashchange", () => {
    if (!_daDangNhap()) {
      if (typeof _xoaDuLieuNhayCam === "function") _xoaDuLieuNhayCam();
      $("#cong")?.classList.remove("is-off");
      return;
    }
    if (!_NAV.sanSang || _NAV.dangApDungHash) return;
    const h = location.hash || "";
    if (h === _NAV.hashHienTai) return;
    _apDungHash(h, true);
  });
  window.addEventListener("pageshow", async (ev) => {
    if (ev.persisted && typeof kiemPhien === "function") {
      const co = await kiemPhien();
      if (!co && typeof _xoaDuLieuNhayCam === "function") _xoaDuLieuNhayCam();
    }
  });
}
/* ================= Tin không gửi được, và khách chưa có chủ =================
 *
 * Hai ô trên dải chỉ số Ca trực đếm hai thứ này từ lâu. Không có gì phía
 * sau con số — và một con số không bấm được là một con số người ta học
 * cách bỏ qua.
 *
 * CLAUDE.md xếp "outbox bỏ cuộc sau 8 lần thử mà không báo ai" vào bảng
 * lỗi nghiêm trọng nhất: tin nhân viên chết, khách chờ mãi không có trả
 * lời. Đếm được là nửa đường; nửa còn lại là gửi lại được.
 */

function dongChet(j) {
  const loi = j.loi || j.last_error ? String(j.loi || j.last_error).slice(0, 160) : "không rõ lý do";
  const ten = j.kenh_ten || j.account_name || j.channel || j.kenh || "kênh đã xoá";
  const khach = j.khach_ten ? ` · ${esc(j.khach_ten)}` : "";
  return `<div class="row">
    <span class="row__flag row__flag--halt"></span>
    <div class="row__main">
      <b>Tin lỗi gửi · ${esc(ten)}${khach}</b>
      <span class="row__sub">${esc(loi)}</span>
      <span class="row__sub">${clock(j.cap_nhat_luc || j.updated_at)}</span>
    </div>
    <div class="row__side">
      <span class="row__nut">
        <button type="button" class="btn btn--sm" data-guilai="${esc(j.id)}">Gửi lại</button>
        <button type="button" class="btn btn--sm btn--ghost" data-bochet="${esc(j.id)}">Bỏ qua</button>
      </span>
    </div>
  </div>`;
}

$("#dsChet")?.addEventListener("click", async (e) => {
  const lai = e.target.closest("[data-guilai]");
  const bo = e.target.closest("[data-bochet]");
  const nut = lai || bo;
  if (!nut) return;
  nut.disabled = true;
  try {
    if (lai) {
      await api(`/outbox/jobs/${lai.dataset.guilai}/retry`, { method: "POST" });
      toast("Đã xếp lại hàng đợi. Theo dõi vài giây xem nó đi được chưa.");
    } else {
      if (!confirm("Bỏ qua tin này? Khách sẽ KHÔNG BAO GIỜ nhận được nó."
                   + " Việc này không hoàn tác được.")) { nut.disabled = false; return; }
      await api(`/outbox/jobs/${bo.dataset.bochet}/cancel`, { method: "POST" });
      toast("Đã bỏ qua.");
    }
    if (typeof loadTongQuanCa === "function") await loadTongQuanCa();
    await loadOverview();
  } catch (err) {
    toast(err.message, true);
    nut.disabled = false;
  }
});

/* ==================== Định tuyến tự động ====================
 *
 * `AutoRoutingWorker` chạy nền từ lâu (agent/main.py), nhưng không màn hình
 * nào tạo được đội hay luật — nên mỗi vòng nó không tìm thấy luật nào và
 * không làm gì. Một hệ thống con hoàn chỉnh nằm ngủ, và không có gì trên
 * dashboard nói rằng nó tồn tại.
 *
 * KHÔNG thay cho "giao khách cho nhân viên". Giao khách gán MỘT KHÁCH lâu
 * dài cho một người; định tuyến chia TỪNG HỘI THOẠI mới cho người đang rảnh.
 * Hai việc khác nhau, chạy song song được.
 */

const dinhTuyen = { doi: [], luat: [], sla: [], nguoi: [], kenh: [] };

function dtTenDoi(id) {
  const d = dinhTuyen.doi.find((x) => x.id === id);
  return d ? d.name : "đội đã xoá";
}

function dtTenKenh(id) {
  if (!id) return "mọi kênh";
  const k = dinhTuyen.kenh.find((x) => x.id === id);
  return k ? (k.display_name || k.channel) : "kênh đã xoá";
}

const DT_MUC = { low: "thấp", normal: "thường", high: "cao", urgent: "gấp" };

async function loadDinhTuyen() {
  if (!state.toiQuyen.has("dinh_tuyen.doc")) return;
  let c;
  try { c = await api("/routing"); } catch (e) { toast(e.message, true); return; }
  dinhTuyen.doi = c.teams || [];
  dinhTuyen.luat = c.rules || [];
  dinhTuyen.sla = c.sla_policies || [];
  dinhTuyen.thanhVien = c.members || [];
  dinhTuyen.canhBao = c.canh_bao || [];

  /* Hai danh sách phụ chỉ để đổ vào ô chọn. Lỗi ở đây KHÔNG được làm hỏng
     cả panel: người không có `nguoi_dung.doc` vẫn phải xem được luật đang
     chạy.

     Nhưng lỗi cũng KHÔNG được nuốt im: ô chọn rỗng trông hệt như "chưa có
     nhân viên nào", và người vận hành sẽ đi tạo nhân viên thay vì đi xem
     mình thiếu quyền gì. `dtThieu` nói ra điều đó ngay trong ô chọn.

     `/channel-accounts` trả về MẢNG chứ không phải `{items}` — đọc nhầm là
     ô chọn kênh rỗng vĩnh viễn, không lỗi, không ai biết. */
  dinhTuyen.loi = [];
  try { dinhTuyen.nguoi = (await api("/nguoi-dung")).nguoi_dung || []; }
  catch { dinhTuyen.nguoi = []; dinhTuyen.loi.push("nhân viên"); }
  try { dinhTuyen.kenh = await api("/channel-accounts") || []; }
  catch { dinhTuyen.kenh = []; dinhTuyen.loi.push("kênh"); }

  const soLuat = dinhTuyen.luat.filter((r) => r.active).length;
  /* Nói thẳng trạng thái NGỦ. "0 luật" là một con số; "không làm gì cả" là
     một câu người vận hành hiểu được ngay. */
  $("#dtTrangThai").textContent = soLuat
    ? `${dinhTuyen.doi.length} đội · ${soLuat} luật đang chạy`
    : "chưa có luật nào — bộ định tuyến KHÔNG làm gì";

  /* Đội hiện kèm THÀNH VIÊN. Trước đây chỉ có form "Thêm vào đội" mà không
     có danh sách, nên "đội này có ai" là câu không có chỗ trả lời. Đội rỗng
     là đội không giao được cho ai — nói thẳng. */
  $("#dtDoi").innerHTML = dinhTuyen.doi.length
    ? dinhTuyen.doi.map((d) => {
        const tv = dinhTuyen.thanhVien.filter((m) => m.team_id === d.id);
        const canh = new Set(dinhTuyen.canhBao.filter((c) => c.team_id === d.id).map((c) => c.user_id));
        return `<div class="row">
        <span class="row__flag row__flag--${d.status !== "active" ? "halt" : tv.length ? "auto" : "assist"}"></span>
        <div class="row__main">
          <b>${esc(d.name)}</b>
          <span class="row__sub">${esc(d.description || "—")}</span>
          <span class="row__sub">${tv.length
            ? tv.map((m) => `<span class="pill${canh.has(String(m.user_id)) ? " pill--warn" : ""}">${
                esc(m.ho_ten || m.ten_dang_nhap)} · tối đa ${m.max_active}${m.is_available ? "" : " · nghỉ"}</span>`).join(" ")
            : '<span class="pill pill--warn">chưa có ai — không giao được cho ai</span>'}</span>
        </div>
      </div>`;
      }).join("")
    : '<p class="empty">Chưa có đội nào.</p>';

  $("#dtCanhBao").innerHTML = dinhTuyen.canhBao.map((c) => `<div class="row">
      <span class="row__flag row__flag--halt"></span>
      <div class="row__main"><span class="row__sub">${esc(c.ly_do)}</span></div>
    </div>`).join("");

  $("#dtLuat").innerHTML = dinhTuyen.luat.length
    ? dinhTuyen.luat.map((r) => `<div class="row">
        <span class="row__flag row__flag--${r.active ? "auto" : "halt"}"></span>
        <div class="row__main">
          <b>${esc(dtTenKenh(r.account_id))} → ${esc(dtTenDoi(r.team_id))}</b>
          <span class="row__sub">mức ${esc(DT_MUC[r.priority] || "bất kỳ")} · trọng số ${r.weight}${r.active ? "" : " · đang tắt"}</span>
        </div>
      </div>`).join("")
    : '<p class="empty">Chưa có luật nào — hội thoại nằm chờ người tự nhận.</p>';

  $("#dtSla").innerHTML = dinhTuyen.sla.length
    ? dinhTuyen.sla.map((s2) => `<div class="row">
        <span class="row__flag row__flag--${s2.active ? "auto" : "halt"}"></span>
        <div class="row__main">
          <b>${esc(dtTenKenh(s2.account_id))} · mức ${esc(DT_MUC[s2.priority] || s2.priority)}</b>
          <span class="row__sub">trả lời đầu ${s2.first_response_minutes} phút · xong ${s2.resolution_minutes} phút${
            s2.business_hours && s2.business_hours.bat_dau != null
              ? ` · giờ riêng ${s2.business_hours.bat_dau}h–${s2.business_hours.ket_thuc}h` : ""}</span>
        </div>
      </div>`).join("")
    : '<p class="empty">Chưa đặt hạn nào.</p>';

  const oDoi = dinhTuyen.doi
    .map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("");
  /* ganLuaChon, KHÔNG gán innerHTML trần: hàm này chạy lại mỗi 6 giây, và
     gán trần là ô chọn nhảy về đầu giữa lúc người ta đang chọn — bấm Thêm
     là thêm NHẦM người vào NHẦM đội, không lỗi nào hiện ra. */
  ganLuaChon($("#dtChonDoi"), oDoi);
  ganLuaChon($("#dtLuatDoi"), oDoi);
  const dtThieu = (ten) => dinhTuyen.loi.includes(ten)
    ? `<option value="">— không đọc được danh sách ${ten}, thiếu quyền? —</option>`
    : "";
  ganLuaChon($("#dtChonNguoi"), dtThieu("nhân viên") + dinhTuyen.nguoi
    .filter((n) => !n.khoa)
    .map((n) => `<option value="${esc(n.id)}">${esc(n.ho_ten || n.ten_dang_nhap)}</option>`)
    .join(""));
  const oKenh = '<option value="">mọi kênh</option>' + dtThieu("kênh")
    + dinhTuyen.kenh
      .map((k) => `<option value="${esc(k.id)}">${esc(k.display_name || k.channel)}</option>`)
      .join("");
  ganLuaChon($("#dtChonKenh"), oKenh);
  ganLuaChon($("#dtSlaKenh"), oKenh);
}

/* Gửi form rồi tải lại. Gom vào một hàm vì bốn form khác nhau đúng ở thân
   yêu cầu, còn phần xử lý lỗi và khoá nút thì giống hệt — và chép bốn lần
   là bốn chỗ để quên `finally`. */
async function dtGui(form, duong, phuong_thuc, dung_than) {
  const nut = form.querySelector("button[type=submit]");
  nut.disabled = true;
  try {
    const d = Object.fromEntries(new FormData(form).entries());
    await api(duong(d), { method: phuong_thuc, body: JSON.stringify(dung_than(d)) });
    form.reset();
    await loadDinhTuyen();
    toast("Đã lưu.");
  } catch (e) {
    toast(e.message, true);
  } finally {
    nut.disabled = false;
  }
}

$("#dtFormDoi")?.addEventListener("submit", (e) => {
  e.preventDefault();
  dtGui(e.currentTarget, () => "/routing/teams", "POST",
        (d) => ({ name: d.name, description: d.description || "" }));
});

$("#dtFormNguoi")?.addEventListener("submit", (e) => {
  e.preventDefault();
  dtGui(e.currentTarget,
        (d) => `/routing/teams/${d.team_id}/members/${d.user_id}`, "PUT",
        (d) => ({ role: "agent", skills: [],
                  max_active: Number(d.max_active) || 20, is_available: true }));
});

$("#dtFormLuat")?.addEventListener("submit", (e) => {
  e.preventDefault();
  /* `account_id` và `priority` rỗng phải thành null, KHÔNG phải chuỗi rỗng:
     máy chủ hiểu null là "mọi kênh / mọi mức", còn chuỗi rỗng thì trượt
     kiểm kiểu và trả 422 với một câu người vận hành không đọc được. */
  dtGui(e.currentTarget, () => "/routing/rules", "POST", (d) => ({
    account_id: d.account_id || null,
    team_id: d.team_id,
    priority: d.priority || null,
    required_skills: [],
    weight: Number(d.weight) || 100,
    active: true,
  }));
});

$("#dtFormSla")?.addEventListener("submit", (e) => {
  e.preventDefault();
  dtGui(e.currentTarget, () => "/routing/sla-policies", "PUT", (d) => ({
    account_id: d.account_id || null,
    priority: d.priority,
    first_response_minutes: Number(d.first_response_minutes),
    resolution_minutes: Number(d.resolution_minutes),
    /* Hai ô trống = {} (giờ chung). Điền một ô mà bỏ ô kia thì gửi nguyên
       để máy chủ trả 422 có câu chữ — đoán hộ ô còn lại là đặt một giờ làm
       việc người quản trị chưa từng chọn. */
    business_hours: (d.bat_dau === "" && d.ket_thuc === "") ? {}
      : { bat_dau: d.bat_dau === "" ? null : Number(d.bat_dau),
          ket_thuc: d.ket_thuc === "" ? null : Number(d.ket_thuc) },
    active: true,
  }));
});

/* ==================== Đếm trước khi xoá (có duyệt) ====================
 *
 * `/api/data-retention/jobs` có từ lâu, không màn hình nào gọi. Điều quan
 * trọng nhất về nó: máy chủ KHÔNG có bộ thực thi xoá cho luồng này — việc
 * duy nhất nó làm được là ĐẾM số bản ghi sẽ bị ảnh hưởng (`execute-dry-run`),
 * sau khi một người KHÁC người tạo đã duyệt. Màn hình phải nói đúng như
 * vậy; gọi nó là "xoá có duyệt" là hứa một việc máy chủ không làm.
 */

const RT_TRANG_THAI = {
  pending_approval: ["chờ người khác duyệt", "assist"],
  approved: ["đã duyệt · chưa chạy đếm", "auto"],
  completed: ["đã đếm", "auto"],
  cancelled: ["đã huỷ", "halt"],
};

function rtKetQua(r) {
  if (!r || !Object.keys(r).length) return "";
  const ten = { conversations: "hội thoại", messages: "tin nhắn", attachments: "tệp",
                contact_points: "danh tính", tags: "nhãn", notes: "ghi chú", consents: "đồng ý" };
  return Object.entries(r).filter(([, v]) => v > 0)
    .map(([k, v]) => `${v} ${ten[k] || k}`).join(" · ") || "không có gì để xoá";
}

async function loadRetention() {
  const o = $("#dsRetention");
  if (!o) return;
  if (!state.toiQuyen.has("khach.xoa")) {
    o.innerHTML = '<p class="empty">Cần quyền khach.xoa để xem mục này.</p>';
    return;
  }
  let ds;
  // Khoá là `jobs`, không phải `items` như outbox. Bản đầu đọc `.items` và
  // panel báo "chưa có yêu cầu" mãi mãi — kịch bản nghiệm thu 11 bắt được.
  try { ds = (await api("/data-retention/jobs")).jobs || []; }
  catch (e) { o.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
  $("#rtNote").textContent = ds.length
    ? `${ds.filter((j) => j.status === "pending_approval").length} đang chờ duyệt`
    : "chưa có yêu cầu nào";
  o.innerHTML = ds.length ? ds.map((j) => {
    let [nhan, co] = RT_TRANG_THAI[j.status] || [j.status, "assist"];
    const cua_toi = String(j.requested_by) === String(state.toiId);
    const nut = [];
    /* Phiếu đã tiêu cho một lần xoá thật. Trạng thái trong CSDL vẫn là
       "approved", nên không có nhánh này thì nó hiện y như phiếu còn dùng
       được — kèm nút Chạy đếm và Huỷ, cả hai đều vô nghĩa với một phiếu đã
       hết hiệu lực. */
    const da_dung = !!j.xoa_thuc_hien_luc;
    if (da_dung) {
      nhan = "đã dùng để xoá · không dùng lại được";
      co = "halt";
    } else if (j.status === "pending_approval") {
      /* Người tạo không tự duyệt được — máy chủ chặn (409). Ẩn nút với họ
         để không tạo ra một cú bấm chắc chắn thất bại. */
      if (!cua_toi) nut.push(`<button type="button" class="btn btn--sm" data-rtduyet="${esc(j.id)}">Duyệt</button>`);
      nut.push(`<button type="button" class="btn btn--sm btn--ghost" data-rthuy="${esc(j.id)}">Huỷ</button>`);
    } else if (j.status === "approved") {
      /* Chạy đếm đếm theo `contact_id`. Phiếu xin từ màn Nhật ký khoá theo
         số điện thoại và thường không gắn khách nào — máy chủ từ chối
         (409 "không còn gắn với khách hàng"). Ẩn nút thay vì để nó trả lỗi:
         màn PDPD ở trên đã hiện sẵn đơn và hội thoại sẽ mất. */
      if (j.dry_run && j.contact_id) nut.push(`<button type="button" class="btn btn--sm" data-rtdem="${esc(j.id)}">Chạy đếm</button>`);
      nut.push(`<button type="button" class="btn btn--sm btn--ghost" data-rthuy="${esc(j.id)}">Huỷ</button>`);
    }
    return `<div class="row">
      <span class="row__flag row__flag--${co}"></span>
      <div class="row__main">
        <b>${esc(j.kind === "delete" ? "Xoá" : j.kind === "export" ? "Xuất" : "Lưu trữ")} · ${
          /* Phiếu xin từ màn Nhật ký khoá theo SỐ, không theo khách — và số
             ấy bị xoá khỏi phiếu ngay khi phiếu được dùng, nên có lúc không
             còn gì để hiện. Nói "không còn hiển thị" chứ đừng in "null…". */
          esc(j.contact_id ? "khách " + String(j.contact_id).slice(0, 8) + "…"
              : j.sdt_che ? "số " + j.sdt_che
              : "số đã ẩn sau khi xoá")
        }${cua_toi ? " · bạn tạo" : ""}</b>
        <span class="row__sub">${esc(j.reason || "")}</span>
        <span class="row__sub">${esc(nhan)} · ${clock(j.requested_at)}${j.result && Object.keys(j.result).length ? " · " + esc(rtKetQua(j.result)) : ""}</span>
      </div>
      <div class="row__side">${nut.length ? `<span class="row__nut">${nut.join("")}</span>` : ""}</div>
    </div>`;
  }).join("") : '<p class="empty">Chưa có yêu cầu nào. Tạo từ hồ sơ khách ở màn Khách hàng.</p>';
}

$("#dsRetention")?.addEventListener("click", async (e) => {
  const duyet = e.target.closest("[data-rtduyet]");
  const dem = e.target.closest("[data-rtdem]");
  const huy = e.target.closest("[data-rthuy]");
  const nut = duyet || dem || huy;
  if (!nut) return;
  const id = duyet?.dataset.rtduyet || dem?.dataset.rtdem || huy?.dataset.rthuy;
  const duong = duyet ? "approve" : dem ? "execute-dry-run" : "cancel";
  nut.disabled = true;
  try {
    const r = await api(`/data-retention/jobs/${id}/${duong}`, { method: "POST" });
    toast(duyet ? "Đã duyệt. Giờ bấm Chạy đếm."
      : dem ? `Đã đếm: ${rtKetQua(r.result)}.` : "Đã huỷ yêu cầu.");
    await loadRetention();
  } catch (err) { toast(err.message, true); nut.disabled = false; }
});

/* Tạo yêu cầu đếm từ hồ sơ khách. Luôn dry_run: máy chủ không thực thi gì
   khác, và gửi dry_run=false là tạo một yêu cầu mãi mãi "đã duyệt" mà không
   bao giờ chạy. */
async function rtYeuCauDem(contactId) {
  const d = await hoiHop({
    tieu_de: "Kiểm đếm dữ liệu sẽ xóa",
    phu: "Chỉ đếm, chưa xoá gì. Một người khác phải duyệt ở Hệ thống & Nhật ký → Sao lưu & Bảo trì. Lý do ghi vào nhật ký.",
    truong: [{ name: "ly_do", label: "Lý do", value: "Khách yêu cầu xoá dữ liệu",
               required: true, maxlength: 500 }],
    nut: "Tạo yêu cầu",
  });
  if (!d || !d.ly_do) return;
  try {
    await api(`/contacts/${contactId}/retention-jobs`, {
      method: "POST",
      body: JSON.stringify({ kind: "delete", reason: d.ly_do, dry_run: true }),
    });
    toast("Đã tạo yêu cầu. Một người khác cần duyệt ở Hệ thống & Nhật ký → Sao lưu & Bảo trì.");
  } catch (e) { toast(e.message, true); }
}

/* ==================== Sức khoẻ từng kênh ==================== */

/* Uỷ quyền lên #contactdetail: khung chi tiết dựng lại innerHTML mỗi lần
   chọn khách, gắn listener lên nút thì mỗi lần dựng lại phải gắn lại. */
$("#contactdetail")?.addEventListener("click", (e) => {
  const b = e.target.closest("[data-contact-rt]");
  if (b) rtYeuCauDem(b.dataset.contactRt);
});

async function kenhSucKhoe(nut) {
  const id = nut.dataset.health;
  const o = document.querySelector(`[data-tokenslot="${id}"]`);
  nut.disabled = true;
  try {
    const d = (await api(`/channel-accounts/${id}/health`)).latest;
    const html = d
      ? `<span class="row__sub">Lần kiểm gần nhất ${clock(d.observed_at)}: <b>${esc(ACCOUNT_STATUS_LABEL[d.status] || d.status)}</b> · <code>${esc(d.code || "")}</code></span>`
      : '<span class="row__sub">Chưa có lần kiểm nào — bấm Xác minh provider.</span>';
    state.sucKhoeKenh = state.sucKhoeKenh || {};
    state.sucKhoeKenh[id] = html;      // để lần dựng lại thẻ vẫn còn
    if (o) o.innerHTML = html;
  } catch (e) { toast(e.message, true); }
  finally { nut.disabled = false; }
}

/* Bấm ảnh trên dòng kho -> xem lớn. Uỷ quyền lên #khoRows vì danh sách dựng
   lại mỗi vòng làm mới; gắn lên từng ảnh là gắn lại mãi. */
$("#khoRows")?.addEventListener("click", (e) => {
  const a = e.target.closest("[data-xemanh]");
  if (!a) return;
  $("#anhLonImg").src = a.src;
  $("#anhLonTen").textContent = a.closest("tr, .dh-card, .row")?.querySelector(".kho-ten, b, .row__title")?.textContent || a.dataset.xemanh;
  $("#anhLon").classList.remove("is-off");
});
const anhLonDong = () => $("#anhLon").classList.add("is-off");
$("#anhLonDong")?.addEventListener("click", anhLonDong);
$("#anhLon")?.addEventListener("click", (e) => { if (e.target === e.currentTarget) anhLonDong(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#anhLon")?.classList.add("is-off"); });

/* BÁO CÓ KHÁCH CẦN NGƯỜI ngay trên máy người trực.
 *
 * Trước 29.10.2026, chuyển người trên Zalo, Instagram, WhatsApp, chat web chỉ
 * làm con số ở mục Ca trực nhảy lên — ai đang ở màn khác, hay đang ở tab
 * khác, thì không thấy gì. Hai lớp, cả hai không cần máy chủ gửi gì thêm:
 *   - tiêu đề tab mang số việc đang chờ: thấy được cả khi tab nằm sau;
 *   - thông báo của hệ điều hành khi số hội thoại chờ người TĂNG (không báo
 *     lần tải đầu: mở dashboard ra mà bị dội mười thông báo cũ là học cách
 *     tắt nó).
 * Ngoài dashboard thì đi đường webhook (canh_gac.bao_nhan_vien). */
const TIEU_DE_GOC = document.title;
let soCanNguoiTruoc = null;

function baoKhachCanNguoi(escalated, tong) {
  document.title = tong ? `(${tong}) ${TIEU_DE_GOC}` : TIEU_DE_GOC;
  const tang = soCanNguoiTruoc !== null && escalated > soCanNguoiTruoc;
  soCanNguoiTruoc = escalated;
  if (!tang || !("Notification" in window) || Notification.permission !== "granted") return;
  try {
    const tb = new Notification("Khách cần người trả lời", {
      body: `${escalated} hội thoại đang chờ người · mở Công việc → Tổng quan ca trực để nhận`,
      tag: "khach-can-nguoi",
    });
    tb.onclick = () => { window.focus(); doiMan("ca"); tb.close(); };
  } catch { /* Vài trình duyệt di động chỉ cho thông báo qua service worker. */ }
}

function veNutThongBao() {
  const o = $("#batThongBao");
  if (!o) return;
  if (!("Notification" in window) || Notification.permission === "granted") { o.hidden = true; return; }
  o.hidden = false;
  if (Notification.permission === "denied") {
    o.textContent = "Trình duyệt đang chặn thông báo của trang này — mở cài đặt trang (biểu tượng ổ khoá) để cho phép, nếu muốn được báo khi có khách cần người.";
    return;
  }
  o.innerHTML = 'Máy này chưa được báo khi có khách cần người. <button type="button" class="btn btn--sm" id="nutThongBao">Bật thông báo</button>';
  $("#nutThongBao").addEventListener("click", async () => {
    try { await Notification.requestPermission(); } catch { /* trình duyệt cũ */ }
    veNutThongBao();
  });
}
veNutThongBao();

function dongBoDemCongViec(n) {
  const so = Number(n) || 0;
  const chu = so > 0 ? String(so) : "";
  if ($("#c-ca")) $("#c-ca").textContent = chu;
  if ($("#c-congviec")) $("#c-congviec").textContent = chu;
}
window.dongBoDemCongViec = dongBoDemCongViec;

async function loadOverview() {
  if (state.toiQuyen && !state.toiQuyen.has("hoi_thoai.doc")) return;
  const o = await api("/overview");
  applyRuntime(o.runtime);
  if (o.public_base_url) PUBLIC_BASE = o.public_base_url;
  drawTape(o.tape);

  // Vẫn giữ `/overview` chạy mọi lúc để nuôi huy hiệu thanh bên và trạng thái
  // runtime, còn 5 khối Tổng quan ca trực nạp qua GET /api/ca-truc/tong-quan
  // trong loadTongQuanCa() khi đang mở `cv-ca-truc`.
  if (o.cong_viec && o.cong_viec.can_xu_ly !== undefined && o.cong_viec.can_xu_ly !== null) {
    dongBoDemCongViec(o.cong_viec.can_xu_ly);
  } else if (state.toiQuyen && !state.toiQuyen.has("cong_viec.doc")) {
    dongBoDemCongViec(0);
  }
  baoKhachCanNguoi(o.conversations.escalated || 0,
    (o.conversations.waiting || 0) + (o.conversations.escalated || 0));
  $("#c-hoithoai").textContent = o.conversations.total || 0;
  $("#rail-cost").textContent = usd(o.cost.total_usd);
}

/* ---------------- hội thoại ---------------- */

/* Nút "Duyệt và gửi" chỉ hiện cho người có `ai.duyet` (tách khỏi
   `hoi_thoai.tra_loi` từ 0058). Máy chủ vẫn chặn — đây là để màn hình không
   mời một 403 mỗi lần bấm. */
function nutDuyetDuoc() {
  return !!(state.toiQuyen && state.toiQuyen.has("ai.duyet"));
}

/* Nhãn nền tảng giao tiếp thống nhất (BA-KENH-01.1):
 * phân biệt nền tảng khách hàng (`Zalo`, `Zalo OA`, `Facebook`, `Instagram`,
 * `WhatsApp`, `Web chat`) với adapter kỹ thuật cũ (`zalocrm`, `chatwoot`)
 * và nguồn chưa xác định (`khong_ro` -> `Chưa xác định`). */
const CHANNEL_LABEL = {
  zalo_personal: "Zalo", zalo_oa: "Zalo OA",
  facebook: "Facebook", messenger: "Facebook", instagram: "Instagram",
  whatsapp: "WhatsApp", webchat: "Web chat", web: "Web chat",
  khong_ro: "Chưa xác định",
};

const ADAPTER_KENH_CU = new Set(["zalocrm", "chatwoot"]);

const KENH_TIEP_NHAN_LABEL = {
  ...CHANNEL_LABEL,
  facebookpage: "Facebook", facebook_comment: "Facebook",
  webwidget: "Web chat",
};

const NEN_TANG_LABEL = {
  facebookpage: "Facebook", facebook: "Facebook", facebook_comment: "Facebook",
  instagram: "Instagram", whatsapp: "WhatsApp",
  webwidget: "Web chat", webchat: "Web chat", web: "Web chat",
  email: "Email", telegram: "Telegram",
  twiliosms: "SMS", line: "LINE", api: "API",
  khong_ro: "Chưa xác định",
};

function _maNenTangThucTe(ch, nenTang, ...phu) {
  const ds = [nenTang, ...phu, ch];
  for (const raw of ds) {
    const k = String(raw || "").trim().toLowerCase();
    if (!k || k === "khong_ro" || ADAPTER_KENH_CU.has(k)) continue;
    return k;
  }
  return "khong_ro";
}

function tenKenhTiepNhan(ch, nenTang, ...phu) {
  const k = _maNenTangThucTe(ch, nenTang, ...phu);
  return KENH_TIEP_NHAN_LABEL[k] || NEN_TANG_LABEL[k] || CHANNEL_LABEL[k] || (k === "khong_ro" ? "Chưa xác định" : k);
}

/* Nền tảng nào chưa có màu riêng thì dùng màu trung tính. */
const NEN_TANG_MAU = {
  zalo: "zalo_personal", "zalo oa": "zalo_oa",
  facebook: "facebook", instagram: "instagram", whatsapp: "whatsapp",
  "web chat": "web", "chưa xác định": "plain",
  email: "chatwoot", telegram: "chatwoot", sms: "chatwoot", line: "chatwoot", api: "chatwoot",
};

function srcBadge(ch, nenTang, ...phu) {
  const k = _maNenTangThucTe(ch, nenTang, ...phu);
  const ten = tenKenhTiepNhan(ch, nenTang, ...phu);
  const mau = NEN_TANG_MAU[ten.toLowerCase()] || (k === "khong_ro" ? "plain" : k);
  const goc = String(ch || "").trim().toLowerCase();
  const title = ADAPTER_KENH_CU.has(goc) && k !== "khong_ro"
    ? `${ten} (dữ liệu lịch sử)`
    : ten;
  return `<span class="src src--${esc(mau)}" title="${esc(title)}">${esc(ten)}</span>`;
}

/* Ngưỡng để một ô chờ chuyển sang màu cảnh báo. Khớp với
   `cho_nguoi_toi_da_phut` trong config — cùng một con số thì thứ người
   trực nhìn thấy trên màn hình và thứ canh gác nhắn cho họ là một. */
const CHO_LAU_PHUT = 30;

function choBadge(phut) {
  if (phut === undefined || phut === null) return "";
  const nhan = phut < 60 ? `chờ ${phut}p`
    : `chờ ${Math.floor(phut / 60)}h${String(phut % 60).padStart(2, "0")}`;
  const lop = phut >= CHO_LAU_PHUT ? " row__wait--lau" : "";
  return `<span class="row__wait${lop}">${nhan}</span>`;
}

function slaBadge(c) {
  if (c.sla_breached) {
    return `<span class="tag tag--halt" title="Đã quá hạn SLA phản hồi đầu tiên">Quá hạn SLA</span>`;
  }
  if (c.sla_warning) {
    const luc = c.first_response_warning_at ? ` (${clock(c.first_response_warning_at)})` : "";
    return `<span class="tag tag--assist" title="Đã tiêu thụ 50% thời hạn SLA phản hồi đầu tiên${esc(luc)}">Sắp hết SLA</span>`;
  }
  return "";
}

/* Hội thoại NHÓM Zalo (thread_type 1). Người trực phải thấy ngay từ danh
 * sách: gõ vào đây là gửi cho CẢ NHÓM, và AI không bao giờ trả lời ở đây —
 * hội thoại nằm trong hàng chờ người là vì vậy, không phải vì AI hỏng. */
function laNhom(c) {
  return Number(c && c.thread_type) === 1;
}

/* Badge Cá nhân / Nhóm cạnh tên trên Compact Inbox (BA-UX-01): màu trung tính,
 * có biểu tượng phân biệt. Đầu khung chi tiết không lặp lại dấu Nhóm (UX-09-01). */
function nhomBadge(c) {
  if (laNhom(c)) {
    return `<span class="tag tag--plain tag--nhom conv-loai" title="Hội thoại nhóm — chỉ nhân viên trả lời, AI không nói trong nhóm"><svg
        width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path
        d="M2.5 20a6.5 6.5 0 0 1 13 0"/><circle cx="17" cy="9" r="2.5"/><path d="M16 14.6a5 5 0 0 1 5.5 5.4"/></svg>Nhóm</span>`;
  }
  return `<span class="tag tag--plain tag--nhom conv-loai" title="Hội thoại cá nhân"><svg
      width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
      stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="3.5"/><path
      d="M5 20a7 7 0 0 1 14 0"/></svg>Cá nhân</span>`;
}

/* Chấm màu và nhãn trạng thái xử lý hội thoại — nguồn duy nhất dùng chung
 * cho Compact Inbox (BA-UX-01) và thanh thông tin hội thoại (BA-HT-01),
 * đọc thẳng từ state/mode/status/assigned_to hiện có, không tạo trạng thái mới. */
function trangThaiChamHT(c, toiId) {
  if (c.state === "resolved" || c.state === "closed" || c.status === "closed") {
    return { lop: "resolved", ten: c.state === "resolved" ? "Đã giải quyết" : "Đã đóng" };
  }
  if (c.mode === "human" && c.assigned_to) {
    const laToi = !!toiId && String(c.assigned_to) === String(toiId);
    const ten = laToi
      ? "Bạn tiếp quản"
      : (c.assigned_to_ten ? `${c.assigned_to_ten} tiếp quản` : "Nhân viên tiếp quản");
    return { lop: "human", ten };
  }
  if (c.status === "escalated" || c.mode === "human") {
    return { lop: "wait", ten: "Chờ tiếp quản" };
  }
  if (c.mode === "assist" || c.status === "assist") {
    const coBanNhap = Array.isArray(c.messages)
      ? c.messages.some((m) => m && m.role === "agent" && m.delivery_status === "draft")
      : (c.last_role === "agent" && c.last_delivery_status === "draft");
    return { lop: "assist", ten: coBanNhap ? "Chờ duyệt" : "AI gợi ý" };
  }
  return { lop: "ai", ten: "AI xử lý" };
}

/* Ai nói câu cuối trong NHÓM (mục 9.5). "còn size M không" mà không kèm
 * tên thì người trực không biết thành viên nào đang chờ — trong khi tên
 * nhóm ở dòng trên là tên CẢ NHÓM. Tin riêng thì không cần: chỉ có khách. */
function nguoiTinCuoi(c) {
  if (!laNhom(c) || !c.last_role) return "";
  if (c.last_role === "customer") return c.last_sender_name || "Thành viên nhóm";
  return { staff: "Nhân viên", agent: "AI", system: "Hệ thống" }[c.last_role] || "";
}

function convRow(c, hangDoi) {
  const tt = trangThaiChamHT(c, state && state.toiId);
  const ai = nguoiTinCuoi(c);
  const kenhTen = tenKenhTiepNhan(c.channel, c.nen_tang, c.account_channel, c.conv_channel);
  const customer = c.customer_name || c.customer || "Khách";
  const unread = Number(c.unread_count || 0);
  const tinHtml = c.typing
    ? `<span class="row__typing"><i></i><i></i><i></i> đang soạn tin…</span>`
    : `<span class="conv-row__msg">${ai ? `<b class="row__ai">${esc(ai)}:</b> ` : ""}${esc(c.last_message || "—")}</span>`;
  const phuPhai = `${slaBadge(c)}${hangDoi === true ? choBadge(c.cho_bao_lau_phut) : unread ? `<span class="unread">${unread}</span>` : ""}`;
  /* Hạn SLA KHÔNG hiện thường trực trên dòng (mục 15.7): chỉ còn huy hiệu khi
   * SẮP hoặc ĐÃ quá hạn (`slaBadge`), và chuông báo người trực. */
  return `<button type="button" class="row conv-row ${state.openConv === c.id ? "is-on" : ""}${unread ? " is-unread" : ""}" data-conv="${c.id}">
    <span class="conv-row__top">
      <span class="conv-row__id">
        <span class="conv-dot conv-dot--${tt.lop}" title="${esc(tt.ten)}" aria-label="${esc(tt.ten)}"></span>
        <span class="conv-row__name" title="${esc(customer)}">${esc(customer)}</span>
        ${nhomBadge(c)}
      </span>
      <span class="row__time">${clock(c.updated_at)}</span>
    </span>
    <span class="conv-row__bottom">
      <span class="conv-row__preview">
        <span class="conv-row__kenh">${esc(kenhTen)}</span>
        <span class="conv-row__sep" aria-hidden="true">·</span>
        ${tinHtml}
      </span>
      ${phuPhai ? `<span class="conv-row__meta">${phuPhai}</span>` : ""}
    </span>
    ${chipNhanDong(c)}
  </button>`;
}

function wireConvRows(scope) {
  $$(`${scope} [data-conv]`).forEach((el) =>
    el.addEventListener("click", async () => {
      const nextId = el.dataset.conv;
      if (typeof donTaoXacNhanChuyenHT === "function" && !(await donTaoXacNhanChuyenHT(nextId))) return;
      state.openConv = nextId;
      state.mobileViewingChat = true;
      $(".convo")?.classList.add("is-chat-active");
      // Đánh dấu do NGƯỜI bấm, không phải do vòng làm mới vẽ lại: chỉ cú
      // bấm mới được kéo màn hình xuống khung chi tiết (xem loadThread).
      state.cuonToiChiTiet = true;
      doiMan("hoithoai");
    })
  );
}

/* Khổ ≤1180px (`app.css`: `.split, .convo` thành MỘT cột) khung chi tiết
 * nằm DƯỚI cả danh sách hội thoại. Bấm một dòng thì nội dung thay đổi ở
 * tận cuối trang, ngoài tầm nhìn — người trực thấy "bấm mà không có gì" và
 * tưởng nút hỏng. Chỉ cuộn khi bố cục đúng là một cột: ở khổ rộng hai khung
 * nằm cạnh nhau, cuộn là giật màn hình vô cớ. */
const KHO_HEP_HOI_THOAI = "(max-width: 1180px)";

function cuonToiChiTietNeuHep() {
  if (!state.cuonToiChiTiet) return;
  state.cuonToiChiTiet = false;
  if (!window.matchMedia || !window.matchMedia(KHO_HEP_HOI_THOAI).matches) return;
  $("#convdetail")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

/* Báo máy chủ "người này đã đọc tới đây".
 *
 * Số "chưa đọc" trên mỗi dòng tính từ `conversation_reads`, và bảng ấy chỉ
 * được ghi qua `POST /inbox/conversations/{id}/read`. Trước đây dashboard
 * KHÔNG gọi route này ở đâu cả: con số chỉ tăng, không bao giờ giảm, và một
 * huy hiệu luôn đỏ là huy hiệu người ta thôi nhìn — đúng lúc nó có ý nghĩa.
 *
 * Gọi lại khi tin KHÁCH mới nhất đổi (khách nhắn thêm trong hội thoại đang
 * mở), không gọi mỗi 6 giây. Chỉ gọi khi tab đang hiện: tab nằm nền thì
 * người trực chưa đọc gì cả, đánh dấu "đã đọc" lúc ấy là nói dối. Hỏng thì
 * KHÔNG toast (vòng 6 giây sẽ bắn toast mãi) nhưng ghi console và không nhớ
 * mốc, để lần vẽ sau thử lại. */
function danhDauDaDoc(id, messages) {
  const tinKhach = (messages || []).filter((m) => m.role === "customer");
  if (!tinKhach.length) return;
  const moc = String(tinKhach[tinKhach.length - 1].id);
  state.docDenTin = state.docDenTin || {};
  if (state.docDenTin[id] === moc) return;
  if (document.visibilityState && document.visibilityState !== "visible") return;
  state.docDenTin[id] = moc;
  api(`/inbox/conversations/${id}/read`, { method: "POST" })
    .then(() => {
      const dong = $(`#convlist [data-conv="${id}"]`);
      dong?.classList.remove("is-unread");
      dong?.querySelector(".unread")?.remove();
      if (state.view === "hoithoai" && state.convLoc && state.convLoc.doc) {
        loadConversations();
      }
    })
    .catch((e) => {
      delete state.docDenTin[id];
      console.warn("Không đánh dấu đã đọc được hội thoại", id, e);
    });
}

$$("#convfilter .chip").forEach((chip) =>
  chip.addEventListener("click", () => {
    state.convFilter = chip.dataset.status;
    $$("#convfilter .chip").forEach((c) => c.classList.toggle("is-on", c === chip));
    loadConversations();
  })
);

function _veDanhSachHoiThoai(list, nextCursor) {
  const nutThem = nextCursor
    ? `<div class="convo__them"><button type="button" class="btn btn--sm btn--ghost" data-conv-them="1">Tải thêm hội thoại</button></div>`
    : "";
  const html = list.length
    ? list.map((c) => convRow(c)).join("") + nutThem
    : `<p class="empty">${state.convTim || state.convNhan || dangLocHopThu()
      ? "Không có hội thoại nào khớp." : "Chưa có hội thoại nào."}</p>`;
  const box = $("#convlist");
  if (!box || box._convListHtml === html) return;
  box._convListHtml = html;
  box.innerHTML = html;
  wireConvRows("#convlist");
}

async function loadConversations(tuyChon = {}) {
  const taiThem = !!(tuyChon && tuyChon.taiThem);
  if (taiThem && !state.convNextCursor) return;
  const listSeq = (state.convListSeq = (state.convListSeq || 0) + 1);
  if (state.convAbort) {
    try { state.convAbort.abort(); } catch { /* ignore */ }
  }
  const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
  state.convAbort = ctrl;
  const reqOpt = ctrl ? { signal: ctrl.signal } : {};

  let query = state.convFilter === "all" ? "" : `&status=${encodeURIComponent(state.convFilter)}`;
  if (state.convTim) query += `&q=${encodeURIComponent(state.convTim)}`;
  if (state.convNhan) query += `&nhan_id=${encodeURIComponent(state.convNhan)}`;
  query += chuoiLocHopThu();
  if (!taiThem) {
    state.convItems = null;
    state.convNextCursor = null;
  } else if (state.convNextCursor) {
    query += `&cursor=${encodeURIComponent(state.convNextCursor)}`;
  }
  napBoLocHopThu();

  const xemKhach = typeof coQuyen === "function" ? coQuyen("khach.doc") : true;
  if (!xemKhach && state.convLoc && Array.isArray(state.convLoc.nhanKhach) && state.convLoc.nhanKhach.length) {
    state.convLoc.nhanKhach = [];
    query = (state.convFilter === "all" ? "" : `&status=${encodeURIComponent(state.convFilter)}`)
      + (state.convTim ? `&q=${encodeURIComponent(state.convTim)}` : "")
      + (state.convNhan ? `&nhan_id=${encodeURIComponent(state.convNhan)}` : "")
      + chuoiLocHopThu()
      + (taiThem && state.convNextCursor ? `&cursor=${encodeURIComponent(state.convNextCursor)}` : "");
  }

  let result;
  let htDs;
  let khDs;
  try {
    [result, htDs, khDs] = await Promise.all([
      api("/inbox/conversations?limit=100" + query, reqOpt),
      api("/nhan/hoi-thoai", reqOpt).catch((e) => {
        if (e && e.name === "AbortError") throw e;
        return null;
      }),
      xemKhach
        ? api("/nhan/khach", reqOpt).catch((e) => {
          if (e && e.name === "AbortError") throw e;
          return null;
        })
        : Promise.resolve({ nhan: [], khoa: true }),
    ]);
  } catch (e) {
    if (e && e.name === "AbortError") return;
    throw e;
  }
  if (listSeq !== state.convListSeq || state.view !== "hoithoai") return;

  if (typeof dongBoDanhMucLocNhan === "function") {
    const daGo = dongBoDanhMucLocNhan(
      htDs ? (htDs.nhan || []) : null,
      khDs ? (khDs.nhan || []) : null,
      !xemKhach,
    );
    if (daGo) {
      return loadConversations();
    }
  } else {
    veLocNhan((htDs && htDs.nhan) || []);
  }

  const moi = result.items || [];
  let gop = moi;
  if (taiThem && Array.isArray(state.convItems)) {
    const daCo = new Set(state.convItems.map((x) => String(x.id)));
    gop = [...state.convItems, ...moi.filter((x) => !daCo.has(String(x.id)))];
  }
  state.convItems = gop;
  state.convNextCursor = result.next_cursor || null;
  _veDanhSachHoiThoai(gop, state.convNextCursor);
  if (state.openConv && !taiThem) await loadThread(state.openConv);
}

$("#convlist")?.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-conv-them]");
  if (!b || b.disabled) return;
  b.disabled = true;
  loadConversations({ taiThem: true }).finally(() => { b.disabled = false; });
});

function _taoNodeMuc(key, html) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html.trim();
  const el = tpl.content.firstElementChild;
  if (el) {
    el.dataset.mucKey = key;
    el._mucHtml = html;
  }
  return el;
}

/* Cập nhật tại chỗ các mục trong `#thread` theo (key, html).
 * VÌ SAO KHÔNG `innerHTML = ...` MỖI NHỊP 6 GIÂY:
 * Đập bỏ `#thread` phá huỷ toàn bộ thẻ `<img>`, làm chiều cao ảnh sụp về 0 rồi
 * nở lại (gây giật layout, tải lại ảnh và đẩy lệch `scrollTop` khi đang đọc tin
 * cũ). Khi dữ liệu tin nhắn không đổi, hàm này không chạm vào DOM chút nào. */
function _dongBoLuongTin(threadEl, mucs, { moiMo, dangODay }) {
  if (!threadEl) return [];
  if (!mucs.length) {
    if (threadEl.dataset.rong !== "1") {
      threadEl.innerHTML = '<p class="empty">Chưa có tin nhắn.</p>';
      threadEl.dataset.rong = "1";
    }
    return [];
  }
  // Nhánh nhanh: đúng số mục, đúng thứ tự khoá và đúng HTML -> 0 DOM mutation.
  if (
    threadEl.dataset.rong !== "1"
    && threadEl.children.length === mucs.length
    && mucs.every((m, i) => {
      const ch = threadEl.children[i];
      return ch && ch.dataset.mucKey === m.key && ch._mucHtml === m.html;
    })
  ) {
    return [];
  }
  delete threadEl.dataset.rong;
  const cuTheoKhoa = new Map();
  [...threadEl.children].forEach((ch) => {
    if (ch.dataset && ch.dataset.mucKey) cuTheoKhoa.set(ch.dataset.mucKey, ch);
    else ch.remove();
  });
  const daDoi = [];
  const khoaMoi = new Set(mucs.map((m) => m.key));
  cuTheoKhoa.forEach((el, k) => {
    if (!khoaMoi.has(k)) el.remove();
  });
  mucs.forEach((m, i) => {
    const cu = cuTheoKhoa.get(m.key);
    const taiViTri = threadEl.children[i] || null;
    if (cu && cu._mucHtml === m.html) {
      if (taiViTri !== cu) threadEl.insertBefore(cu, taiViTri);
      return;
    }
    const moi = _taoNodeMuc(m.key, m.html);
    if (!moi) return;
    if (cu && cu.parentNode === threadEl) {
      cu.replaceWith(moi);
      if (threadEl.children[i] !== moi) threadEl.insertBefore(moi, threadEl.children[i] || null);
    } else {
      threadEl.insertBefore(moi, taiViTri);
    }
    daDoi.push(moi);
  });
  if (moiMo || dangODay) {
    threadEl._tuCuonDay = true;
    threadEl.scrollTop = threadEl.scrollHeight;
    daDoi.forEach((el) => {
      el.querySelectorAll("img").forEach((img) => {
        if (!img.complete) {
          img.addEventListener("load", () => {
            if (threadEl._tuCuonDay) threadEl.scrollTop = threadEl.scrollHeight;
          }, { once: true });
        }
      });
    });
  }
  return daDoi;
}

async function loadThread(id) {
  const threadSeq = (state.convThreadSeq = (state.convThreadSeq || 0) + 1);
  let c;
  let ghiChu = [];
  let deXuat = [];
  try {
    /* Thẻ đề xuất hành động của AI (mục 17) xen trong luồng như ghi chú —
     * hỏng thì luồng tin vẫn hiện, chỉ thiếu thẻ. */
    [c, ghiChu, deXuat] = await Promise.all([
      api("/inbox/conversations/" + id),
      api(`/inbox/conversations/${id}/ghi-chu`).then((r) => r.ghi_chu).catch(() => []),
      api(`/ai-de-xuat?hoi_thoai=${encodeURIComponent(id)}`).then((r) => r.de_xuat).catch(() => []),
    ]);
  }
  catch (e) {
    if (threadSeq !== state.convThreadSeq || state.view !== "hoithoai") return;
    const cd = $("#convdetail");
    if (cd) {
      delete cd.dataset.convId;
      delete cd.dataset.headSig;
      delete cd.dataset.formSig;
      cd.innerHTML = '<p class="empty">Không tìm thấy hội thoại.</p>';
    }
    if (state.openConv === id && (!e || e.ma === 404 || e.ma === 403 || e.ma === 422)) {
      state.openConv = null;
      state.mobileViewingChat = false;
      $(".convo")?.classList.remove("is-chat-active");
      $$("#convlist .row.is-on").forEach((r) => r.classList.remove("is-on"));
      if (e && e.message) toast(e.message, true);
      if (typeof _dongBoUrl === "function") _dongBoUrl("replace");
    }
    return;
  }
  if (threadSeq !== state.convThreadSeq || state.openConv !== id || state.view !== "hoithoai") return;

  const nhom = laNhom(c);
  /* Ghi chú nội bộ nằm XEN trong luồng theo thời gian — xem `xenGhiChu`. */
  const msgs = xenGhiChu(c.messages, ghiChu, deXuat).map((muc, idx) => {
    if (muc.loai === "ghichu") {
      return { key: `g:${muc.g.id || muc.g.tao_luc || idx}`, html: veGhiChuTrongLuong(muc.g) };
    }
    if (muc.loai === "dexuat") {
      return { key: `d:${muc.d.id || muc.d.tao_luc || idx}`, html: veTheDeXuat(muc.d) };
    }
    const m = muc.m;
    const draft = m.role === "agent" && m.delivery_status === "draft";
    /* Trong nhóm, "Khách" không nói được ai gõ câu nào: tên trên đầu hội
     * thoại là tên NHÓM. Lấy tên người gửi của chính tin này. */
    const nguoiGui = nhom && m.role === "customer" ? (m.sender_name || "Thành viên nhóm") : "";
    const who = tenTacGia(m, nguoiGui, c.customer_name)
      || { customer: "Khách hàng", agent: "AI Agent", staff: "Nhân viên", system: "Hệ thống" }[m.role] || m.role;
    /* MỘT dòng chuẩn dưới mỗi tin: Thời gian · Người gửi · Trạng thái.
     * Thông tin kỹ thuật (độ tin cậy, nguồn, thời gian xử lý, model, chi phí)
     * KHÔNG hiện mặc định — người trực đọc hội thoại, không đọc nhật ký máy;
     * chúng nằm trong "Chi tiết" / "Xem căn cứ" của từng tin. */
    const meta = [gioTin(m.created_at), who, trangThaiTin(m)].filter(Boolean).join(" · ");

    /* Ảnh khách gửi. Đường dẫn đã trỏ qua proxy từ lúc đọc webhook, nên
       hiện được bằng chính phiên dashboard — người trực không phải đăng
       nhập hệ thống trung gian lần nữa chỉ để xem một tấm ảnh.

       Ảnh nằm TRÊN bong bóng chữ: khách gửi ảnh trước rồi mới gõ chú
       thích, và đảo thứ tự làm người đọc hiểu ngược ý họ. */
    /* Nguồn ảnh: URL của nhà cung cấp nếu có, còn không thì đường phục vụ
     * tệp của chính hệ thống.
     *
     * Tin NHÂN VIÊN gửi không có `url` — `queue_file` chỉ lưu `storage_key`,
     * tức đường dẫn trên máy chủ. Vẽ thẳng `url` cho ra ảnh vỡ: người trực
     * gửi ảnh cho khách xong, nhìn lại khung chat thì thấy biểu tượng hỏng.
     */
    const nguonAnh = (a) => a.url || (a.id ? `/api/attachments/${a.id}/file` : "");

    const anh = (m.attachments || []).length
      ? `<div class="msg__anh">${m.attachments.map((a) => {
        const src = nguonAnh(a);
        const ten = (a.metadata && a.metadata.caption) || "";
        if (!src) return "";
        return (a.kind || a.loai) === "image"
          ? `<a href="${esc(src)}" target="_blank" rel="noopener" title="${esc(ten)}">
                 <img src="${esc(src)}" alt="${esc(ten || "ảnh")}" loading="lazy"></a>`
          : `<a class="msg__file" href="${esc(src)}" target="_blank" rel="noopener">
                 📎 ${esc(ten || a.kind || "tệp đính kèm")}</a>`;
      }).join("")}</div>`
      : "";

    /* Không lặp lại tên tệp dưới ảnh.
     *
     * `queue_file` đặt nội dung tin BẰNG chú thích, và chú thích mặc định là
     * tên tệp. Vẽ cả hai thì khung chat hiện ảnh rồi ngay dưới là một bong
     * bóng xanh ghi "WIN_20241105_22_45_28_Pro.jpg" — Messenger và Zalo đều
     * không làm vậy: ảnh tự nói lên nó là gì. */
    const tenTep = (m.attachments || [])
      .map((a) => (a.metadata && a.metadata.caption) || "").filter(Boolean);
    const chuTrung = m.content && tenTep.includes(m.content.trim());

    /* Sửa NGAY TẠI bong bóng, không mở hộp thoại đè lên.
     *
     * Người sửa cần đọc lại câu khách vừa hỏi ngay phía trên trong lúc gõ —
     * một hộp thoại che mất đúng thứ họ cần nhìn, và họ sẽ đóng/mở nó vài
     * lần cho mỗi lần sửa. */
    const dangSua = draft && state.dangSua === m.id;
    const than = dangSua
      ? `<div class="msg__sua">
           <textarea class="msg__sua-o" data-sua-o rows="1"
             aria-label="Sửa nội dung bản nháp">${esc(m.content || "")}</textarea>
           <div class="msg__sua-chan">
             <span class="msg__sua-dem" data-sua-dem></span>
             <span class="msg__sua-nut">
               <button type="button" class="btn btn--sm" data-edit-cancel>Huỷ</button>
               ${nutDuyetDuoc() ? `<button type="button" class="btn btn--sm btn--go" data-approve="${m.id}">Duyệt và gửi</button>` : ""}
             </span>
           </div>
         </div>`
      : (m.content && !chuTrung ? `<div class="msg__bubble">${esc(m.content)}</div>` : "");

    /* Bản AI để đối chiếu, mặc định GẤP LẠI. Bung sẵn thì mỗi tin đã sửa
     * chiếm hai lần chỗ trong luồng, và người trực cuộn nhiều gấp đôi để
     * đọc một hội thoại — cái giá ấy trả mỗi ngày, còn nhu cầu đối chiếu
     * thì thỉnh thoảng. */
    const banGoc = m.noi_dung_goc
      ? `<button type="button" class="msg__goc-nut" data-xem-goc="${m.id}">
           ${state.xemGoc === m.id ? "ẩn bản AI" : "xem bản AI"}
         </button>`
      : "";

    return {
      key: `m:${m.id}`,
      html: `<div class="msg msg--${m.role} ${draft ? "msg--draft" : ""} ${dangSua ? "msg--dangsua" : ""}">
      ${nguoiGui ? `<div class="msg__nguoi">${esc(nguoiGui)}</div>` : ""}
      ${anh}
      ${than}
      ${m.noi_dung_goc && state.xemGoc === m.id
          ? `<div class="msg__goc"><span class="msg__goc-nhan">Bản AI đã viết</span>${esc(m.noi_dung_goc)}</div>`
          : ""}
      <div class="msg__meta">
        <span>${esc(meta)}</span>
        ${ghiChuNguoiXuLy(m)}
        ${banGoc}
        ${nutChiTietTin(m, draft)}
        ${draft && !dangSua && nutDuyetDuoc() ? `<button type="button" class="btn btn--sm" data-edit="${m.id}">Sửa</button>
          <button type="button" class="btn btn--sm btn--go" data-approve="${m.id}">Duyệt và gửi</button>
          <button type="button" class="btn btn--sm btn--ghost" data-tu-choi-nhap="${m.id}">Từ chối</button>` : ""}
      </div>
      ${veChiTietTin(m, draft)}
    </div>`,
    };
  });
  if (c.typing) {
    msgs.push({ key: "typing", html: '<div class="msg msg--agent"><div class="typing"><i></i><i></i><i></i></div></div>' });
  }

  /* AI giữ hay NGƯỜI giữ — và người nào. Luật nút (trạng thái × quyền) nằm
   * ở `hanhDongXuLy` (03b-thanh-hoi-thoai.js), một hàm thuần test chạy thật.
   * `assigned_to` so với `state.toiId` (nạp từ /toi lúc kiểm phiên). */
  const nguoiGiu = c.mode === "human" ? (c.assigned_to ? String(c.assigned_to) : "") : "";
  const laCuaToi = !!nguoiGiu && nguoiGiu === String(state.toiId || "");
  /* "Chuyển nhân viên…" chỉ hiện khi máy chủ nói người này giao được cho người khác
   * (quản trị, hoặc quản lý của KÊNH này). Hỏi MỘT lần mỗi kênh rồi nhớ —
   * không hỏi mỗi 6 giây. */
  state.convDangMo = c;
  if (typeof donTaoKiemTraChuyenHoiThoai === "function") donTaoKiemTraChuyenHoiThoai(String(c.id));
  // Đề xuất AI của hội thoại đang mở — "Lịch sử xử lý" trong panel Chi tiết
  // (19-trach-nhiem.js) gộp chúng vào cùng dòng thời gian, không tải lại.
  state.deXuatDangMo = { id: String(c.id), ds: deXuat || [] };
  state.giaoDuoc = state.giaoDuoc || {};
  const giaoDuoc = state.giaoDuoc[c.account_id];
  if (giaoDuoc === undefined && state.toiQuyen && state.toiQuyen.has("hoi_thoai.nhan")) {
    state.giaoDuoc[c.account_id] = null;
    api(`/inbox/conversations/${id}/nguoi-nhan-duoc`)
      .then((r) => {
        state.giaoDuoc[c.account_id] = !!r.co_the_giao_khac;
        if (r.co_the_giao_khac && state.openConv === id) loadThread(id);
      })
      .catch(() => { state.giaoDuoc[c.account_id] = false; });
  }
  /* Nhãn và ghi chú nội bộ có quyền riêng từ 0058 (`hoi_thoai.ghi_chu`).
   * Vẽ nút cho người không có quyền là mời một 403 mỗi lần bấm. */
  const traLoiDuoc = !!(state.toiQuyen && state.toiQuyen.has("hoi_thoai.tra_loi"));
  const ghiChuDuoc = !!(state.toiQuyen && state.toiQuyen.has("hoi_thoai.ghi_chu"));
  const ghi = ghiChuDuoc && dangGhiChu(id);
  const aiBat = state.runtime ? state.runtime.enabled !== false : true;
  const hd = hanhDongXuLy(c, { toiId: state.toiId, quyen: state.toiQuyen, giaoDuoc: !!giaoDuoc, aiBat });

  const detailEl = $("#convdetail");
  const thread_cu = $("#thread");
  const cungHT = !!(detailEl && detailEl.dataset.convId === String(c.id) && thread_cu);

  /* Nhớ bản nháp, con trỏ và vị trí cuộn trước khi cập nhật các phần thay đổi. */
  const o_cu = $("#replyform") ? $('#replyform [name="text"]') : null;
  const dang_focus = o_cu && document.activeElement === o_cu;
  const con_tro = o_cu ? o_cu.selectionStart : null;
  const o_sua_cu = $("[data-sua-o]");
  const sua_dang_focus = o_sua_cu && document.activeElement === o_sua_cu;
  const sua_con_tro = o_sua_cu ? o_sua_cu.selectionStart : null;
  // Cách đáy dưới 40px thì coi như đang theo dõi tin mới -> cuộn tiếp.
  // Ở xa hơn nghĩa là đang đọc đoạn cũ -> giữ nguyên chỗ họ đang đọc.
  const dang_o_day = !thread_cu
    || thread_cu.scrollHeight - thread_cu.scrollTop - thread_cu.clientHeight < 40;
  const drawer_cu = $("#convo-drawer");
  const backdrop_cu = $("#convo-drawer-backdrop");
  const giuDrawer = !!(drawer_cu && backdrop_cu && state.moChiTietHT === String(c.id));
  const drawer_cuon_cu = giuDrawer ? ($(".convo-drawer__content")?.scrollTop || 0) : 0;

  const headHtml = veThanhThongTin(c, hd);
  const formSig = JSON.stringify([traLoiDuoc, ghiChuDuoc, ghi, nhom]);
  const formSoan = (traLoiDuoc || ghiChuDuoc) ? `
    <form class="convo__bar${ghi ? " convo__bar--ghichu" : ""}" id="replyform">
      ${veCheDoSoan(id, ghiChuDuoc)}
      <div class="convo__soan">
        <textarea name="text" required aria-label="${ghi ? "Ghi chú nội bộ" : "Trả lời khách"}"
          placeholder="${ghi ? "Ghi chú nội bộ — chỉ nhân viên thấy, KHÔNG gửi cho khách…"
      : nhom ? "Nhắn cho CẢ NHÓM — mọi thành viên đều thấy…" : "Nhắn trực tiếp cho khách…"}"></textarea>
        ${ghi ? "" : `<span class="convo__dinhkem">
          <button type="button" class="btn btn--sm" data-dinhkem title="Gửi ảnh hoặc tài liệu">📎</button>
          <input type="file" id="tep-dinhkem" accept="image/jpeg,image/png,image/webp,image/gif,application/pdf" hidden>
        </span>`}
        <button type="submit" class="btn ${ghi ? "btn--ghichu" : "btn--primary"}">${ghi ? "Lưu ghi chú" : "Gửi"}</button>
      </div>
    </form>` : "";

  let daDoiHead = false;
  let daDoiForm = false;
  let daDoiTin = [];

  if (!cungHT) {
    if (giuDrawer) {
      drawer_cu.remove();
      backdrop_cu.remove();
    }
    detailEl.innerHTML = `
      ${veThanhThongTin(c, hd)}
      ${giuDrawer ? "" : veChiTietHoiThoai(c, laCuaToi)}
      <div class="thread" id="thread"></div>
      ${formSoan}`;
    detailEl.dataset.convId = String(c.id);
    detailEl.dataset.headSig = headHtml;
    detailEl.dataset.formSig = formSig;
    daDoiHead = true;
    daDoiForm = true;
    const threadMoi = $("#thread");
    if (threadMoi) {
      threadMoi.addEventListener("scroll", () => {
        if (threadMoi.scrollHeight - threadMoi.scrollTop - threadMoi.clientHeight >= 40) {
          threadMoi._tuCuonDay = false;
        }
      }, { passive: true });
      daDoiTin = _dongBoLuongTin(threadMoi, msgs, { moiMo: true, dangODay: true });
    }
    if (giuDrawer) {
      detailEl.appendChild(backdrop_cu);
      detailEl.appendChild(drawer_cu);
      if (typeof capNhatChiTietHoiThoai === "function") capNhatChiTietHoiThoai(drawer_cu, c, laCuaToi);
      const content = $(".convo-drawer__content");
      if (content && drawer_cuon_cu > 0) content.scrollTop = drawer_cuon_cu;
    } else {
      const d = $("#convo-drawer");
      if (d && d.classList.contains("is-animating")) {
        d.addEventListener("animationend", () => d.classList.remove("is-animating"), { once: true });
      }
    }
  } else {
    // Cùng hội thoại: chỉ cập nhật phần thực sự đổi (tiêu đề, ngăn Chi tiết, tin, ô soạn).
    if (headHtml !== detailEl.dataset.headSig) {
      const oldHead = detailEl.querySelector(".convo__title");
      const tpl = document.createElement("template");
      tpl.innerHTML = headHtml.trim();
      const newHead = tpl.content.firstElementChild;
      if (oldHead && newHead) oldHead.replaceWith(newHead);
      detailEl.dataset.headSig = headHtml;
      daDoiHead = true;
    }
    if (state.moChiTietHT === String(c.id)) {
      if (drawer_cu) {
        if (typeof capNhatChiTietHoiThoai === "function") capNhatChiTietHoiThoai(drawer_cu, c, laCuaToi);
        const content = $(".convo-drawer__content");
        if (content && drawer_cuon_cu > 0) content.scrollTop = drawer_cuon_cu;
      } else {
        const htmlDrawer = veChiTietHoiThoai(c, laCuaToi);
        if (htmlDrawer) {
          const t = document.createElement("div");
          t.innerHTML = htmlDrawer;
          while (t.firstChild) detailEl.appendChild(t.firstChild);
        }
      }
    } else if (drawer_cu || backdrop_cu) {
      drawer_cu?.remove();
      backdrop_cu?.remove();
    }
    daDoiTin = _dongBoLuongTin(thread_cu, msgs, { moiMo: false, dangODay: dang_o_day });
    if (formSig !== detailEl.dataset.formSig) {
      const oldForm = $("#replyform");
      if (formSoan) {
        const tpl = document.createElement("template");
        tpl.innerHTML = formSoan.trim();
        const newForm = tpl.content.firstElementChild;
        if (oldForm && newForm) oldForm.replaceWith(newForm);
        else if (newForm) detailEl.appendChild(newForm);
      } else {
        oldForm?.remove();
      }
      detailEl.dataset.formSig = formSig;
      daDoiForm = true;
    }
  }

  state.vuaMoChiTietHT = null;

  danhDauDaDoc(id, c.messages);
  cuonToiChiTietNeuHep();
  if (state.mobileViewingChat) {
    $(".convo")?.classList.add("is-chat-active");
  } else if (!state.openConv) {
    $(".convo")?.classList.remove("is-chat-active");
  }

  if (daDoiForm) {
    const o_moi = $('#replyform [name="text"]');
    const nhap = state.nhapTheoHoiThoai && state.nhapTheoHoiThoai[khoaNhap(id)];
    if (o_moi && nhap) {
      o_moi.value = nhap;
      if (dang_focus) {
        o_moi.focus();
        const vt = con_tro == null ? nhap.length : Math.min(con_tro, nhap.length);
        o_moi.setSelectionRange(vt, vt);
      }
    }
    if (o_moi && state.soanVuaDoi) {
      state.soanVuaDoi = false;
      o_moi.focus();
    }
    if (o_moi) {
      ganMauNhanh(o_moi);
      o_moi.addEventListener("input", () => {
        state.nhapTheoHoiThoai = state.nhapTheoHoiThoai || {};
        state.nhapTheoHoiThoai[khoaNhap(id)] = o_moi.value;
      });
      o_moi.addEventListener("keydown", (ev) => {
        if (ev.key !== "Enter" || ev.shiftKey || ev.isComposing || ev.keyCode === 229) return;
        ev.preventDefault();
        $("#replyform").requestSubmit();
      });
    }
  }

  /* Chỉ gắn sự kiện trên các node tin vừa thêm/đổi — không gắn trùng lên tin cũ. */
  const ganTin = (goc) => {
    const o_sua = goc.querySelector("[data-sua-o]");
    if (o_sua) {
      if (state.suaText != null) o_sua.value = state.suaText;
      else state.suaText = o_sua.value;
      const dem = goc.querySelector("[data-sua-dem]");
      const gian = () => {
        o_sua.style.height = "auto";
        o_sua.style.height = Math.min(o_sua.scrollHeight, 420) + "px";
        if (dem) dem.textContent = o_sua.value.trim().length + " / 4000 ký tự";
      };
      gian();
      o_sua.addEventListener("input", () => { state.suaText = o_sua.value; gian(); });
      o_sua.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") {
          state.dangSua = null; state.suaText = null; loadThread(id); return;
        }
        if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey) && !ev.isComposing) {
          ev.preventDefault();
          $(`[data-approve="${state.dangSua}"]`)?.click();
        }
      });
      if (sua_dang_focus) {
        o_sua.focus();
        const vt = sua_con_tro == null ? o_sua.value.length : Math.min(sua_con_tro, o_sua.value.length);
        o_sua.setSelectionRange(vt, vt);
      } else if (state.suaVuaMo) {
        o_sua.focus();
        o_sua.setSelectionRange(o_sua.value.length, o_sua.value.length);
        state.suaVuaMo = false;
      }
    }
    goc.querySelectorAll("[data-edit]").forEach((b) => b.addEventListener("click", () => {
      state.dangSua = b.dataset.edit;
      state.suaText = null;
      state.suaVuaMo = true;
      loadThread(id);
    }));
    goc.querySelectorAll("[data-edit-cancel]").forEach((b) => b.addEventListener("click", () => {
      state.dangSua = null; state.suaText = null; loadThread(id);
    }));
    goc.querySelectorAll("[data-xem-goc]").forEach((b) => b.addEventListener("click", () => {
      state.xemGoc = state.xemGoc === b.dataset.xemGoc ? null : b.dataset.xemGoc;
      loadThread(id);
    }));
    goc.querySelectorAll("[data-approve]").forEach((b) =>
      b.addEventListener("click", async () => {
        const mid = b.dataset.approve;
        const coSua = state.dangSua === mid;
        const gui = (xac_nhan) => api("/messages/" + mid + "/approve", {
          method: "POST",
          body: coSua ? JSON.stringify({ noi_dung: state.suaText || "", xac_nhan }) : undefined,
        });
        try {
          let r;
          try {
            r = await gui(false);
          } catch (e) {
            const ct = e.chi_tiet;
            if (!ct || !ct.can_xac_nhan) throw e;
            const dong_y = confirm(
              "Nội dung có cụm bị cấm trong quảng cáo mỹ phẩm:\n\n    "
              + (ct.cum || []).join(", ")
              + "\n\nAgent bị chặn không được nói những cụm này với khách.\n"
              + "Vẫn gửi? Lần bỏ qua này sẽ vào nhật ký."
            );
            if (!dong_y) return;
            r = await gui(true);
          }
          state.dangSua = null; state.suaText = null;
          toast(r && r.ok ? (coSua ? "Đã gửi bản đã sửa." : "Đã gửi cho khách.")
            : "Không gửi được: " + (r && r.detail), !(r && r.ok));
          refresh();
        } catch (e) { toast(e.message, true); }
      })
    );
  };
  daDoiTin.forEach(ganTin);

  if (daDoiHead) {
    const openContact = $("#open-contact");
    if (openContact) openContact.addEventListener("click", () => {
      if (state.toiQuyen && !state.toiQuyen.has("khach.doc")) return;
      openCustomer(openContact.dataset.contact);
    });
  }

  if (daDoiForm) {
    const nutKem = $("[data-dinhkem]");
    const oTep = $("#tep-dinhkem");
    if (nutKem && oTep) {
      nutKem.addEventListener("click", () => oTep.click());
      oTep.addEventListener("change", async () => {
        const f = oTep.files && oTep.files[0];
        if (!f || dangGhiChu(id)) return;
        if (state.toiQuyen && !state.toiQuyen.has("hoi_thoai.tra_loi")) {
          toast("Bạn không có quyền gửi tệp cho khách.", true);
          return;
        }
        nutKem.disabled = true;
        const chu = nutKem.textContent;
        nutKem.textContent = "⏳";
        try {
          const fd = new FormData();
          fd.append("tep", f);
          const oChu = $('#replyform [name="text"]');
          if (oChu && oChu.value.trim()) fd.append("chu_thich", oChu.value.trim());
          const r = await fetch(`/api/conversations/${id}/send-file`, {
            method: "POST", body: fd, credentials: "same-origin",
          });
          if (!r.ok) {
            const loi = await r.json().catch(() => ({}));
            throw new Error(loi.detail || `Không gửi được (HTTP ${r.status})`);
          }
          toast("Đã gửi tệp cho khách.");
          if (oChu) {
            oChu.value = "";
            if (state.nhapTheoHoiThoai) delete state.nhapTheoHoiThoai[khoaNhap(id)];
          }
          refresh();
        } catch (e) {
          toast(e.message, true);
        } finally {
          oTep.value = "";
          nutKem.disabled = false;
          nutKem.textContent = chu;
        }
      });
    }

    if ($("#replyform")) {
      $("#replyform").addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const text = new FormData(ev.target).get("text").trim();
        if (!text) return;
        const laGhiChu = dangGhiChu(id);
        try {
          const r = await guiTuKhungSoan(id, text, laGhiChu);
          if (laGhiChu) toast("Đã lưu ghi chú nội bộ — khách không thấy.");
          else toast(r.ok ? "Đã gửi." : "Không gửi được: " + r.detail, !r.ok);
          ev.target.reset();
          if (state.nhapTheoHoiThoai) {
            delete state.nhapTheoHoiThoai[laGhiChu ? `${id}:ghichu` : String(id)];
          }
          refresh();
        } catch (e) { toast(e.message, true); }
      });
    }
  }
}

document.addEventListener("click", async (ev) => {
  if (ev.target.closest("#btn-convo-back")) {
    if (typeof donTaoXacNhanChuyenHT === "function" && !(await donTaoXacNhanChuyenHT(null))) return;
    const daMo = Boolean(state.openConv || state.mobileViewingChat);
    state.openConv = null;
    state.mobileViewingChat = false;
    state.moChiTietHT = null;
    $(".convo")?.classList.remove("is-chat-active");
    $$("#convlist .row.is-on").forEach((r) => r.classList.remove("is-on"));
    const cd = $("#convdetail");
    if (cd) {
      delete cd.dataset.convId;
      delete cd.dataset.headSig;
      delete cd.dataset.formSig;
      cd.innerHTML = '<p class="empty">Chọn một hội thoại ở cột bên trái để xem chi tiết.</p>';
    }
    if (daMo && typeof _dongNganHoacQuayLai === "function") _dongNganHoacQuayLai("#/hoithoai");
  }
});

/* ---------------- Thanh thông tin hội thoại (mục 6 của bảng việc) ----------------
 *
 * Cấu trúc chủ dự án chốt (22.11.2026):
 *
 *   Tên khách hàng | Nhãn hội thoại | Customer 360 | Hành động xử lý | Chi tiết
 *
 * Trước bản này thanh ấy chở MƯỜI thứ một lúc: trạng thái, SLA, kênh, chế
 * độ, ưu tiên, version, ba bốn nút xử lý, nút ghi chú. Người trực mở hội
 * thoại để đọc khách nói gì — mười thứ thường trực là mười thứ mắt phải
 * nhảy qua trước khi tới câu đầu tiên. Nên:
 *
 *   · trạng thái, kênh, chế độ AI/Mode    -> bỏ (danh sách bên trái đã có),
 *                                           hoặc vào "Chi tiết" khi cần;
 *   · ưu tiên, Version, SLA               -> "Chi tiết" (SLA không hiện
 *                                           thường trực — cảnh báo SLA tới
 *                                           người trực qua chuông);
 *   · ghi chú nội bộ                      -> một kiểu soạn trong ô soạn tin;
 *   · nút xử lý                           -> MỘT nút chính + menu "⋯".
 *
 * Tệp riêng vì `03-hoi-thoai.js` đã gần trần 1000 dòng. Đặt tên `03b` để
 * đóng gói nằm ngay sau 03, trước Customer 360 (04).
 */

/* Các hành động xử lý. `id` giữ đúng id nút cũ: trình nghe ở dưới và các
 * test nút chết tìm theo id viết đủ. */
const HANH_DONG_HT = {
  tiepQuan: {
    id: "btn-take", nhan: "Tiếp quản", lop: "btn--primary",
    goi_y: "Chủ động nhận hội thoại về mình và dừng AI tự động trả lời"
  },
  tiepQuanCho: {
    id: "btn-take", nhan: "Tiếp quản", lop: "btn--primary",
    goi_y: "Nhận xử lý hội thoại đang chờ nhân viên"
  },
  phanCong: {
    id: "btn-giao", nhan: "Phân công nhân viên", lop: "",
    goi_y: "Giao hội thoại cho nhân viên phụ trách cùng kênh"
  },
  giao: {
    id: "btn-giao", nhan: "Chuyển nhân viên", lop: "",
    goi_y: "Chuyển hội thoại cho nhân viên khác cùng kênh"
  },
  ketThuc: {
    id: "btn-release", nhan: "Trả về AI", lop: "",
    goi_y: "Ngừng tiếp quản và trả quyền xử lý về AI Agent (chế độ gợi ý)"
  },
  tuTraLoi: {
    id: "btn-chedo", nhan: "Để agent tự trả lời", lop: "", che_do: "auto",
    goi_y: "AI tự gửi câu trả lời cho khách, không chờ duyệt"
  },
  duyetTruoc: {
    id: "btn-chedo", nhan: "Duyệt trước khi gửi", lop: "", che_do: "assist",
    goi_y: "AI soạn sẵn câu trả lời và chờ bạn duyệt trước khi gửi"
  },
  giaiQuyet: {
    id: "btn-giai-quyet", nhan: "Đã giải quyết", lop: "btn--primary",
    goi_y: "Đánh dấu hoàn tất và đóng hội thoại"
  },
  moLai: {
    id: "btn-mo-lai", nhan: "Mở lại", lop: "btn--primary",
    goi_y: "Mở lại hội thoại đã giải quyết để tiếp tục xử lý"
  },
};

/* Hội thoại này, với người này, được làm gì — và việc nào là việc CHÍNH (BA-HT-01).
 *
 * Hàm THUẦN (không đọc `state`, không đụng DOM) để test chạy thật được bằng
 * node trên từng ô của bảng trạng thái × quyền × cấu hình AI × nhóm.
 *
 * `ng` = { toiId, quyen: Set, giaoDuoc: bool, aiBat?: bool }.
 * Trả { chinh, them: [...], giu }.
 *
 * Máy chủ vẫn chặn từng việc (`hoi_thoai.nhan`, luật can_assign/can_release).
 * Ẩn nút ở đây là để màn hình không mời một 403 hoặc thao tác vô nghĩa (như
 * "Trả về AI" trong hội thoại nhóm hoặc khi AI đã tắt). */
function hanhDongXuLy(c, ng) {
  const co = (q) => !!(ng && ng.quyen && ng.quyen.has(q));
  const kq = { chinh: null, them: [], giu: "" };
  const nguoiGiu = c.mode === "human" && c.assigned_to ? String(c.assigned_to) : "";
  const laCuaToi = !!nguoiGiu && nguoiGiu === String((ng && ng.toiId) || "");
  const nguoiKhacGiu = !!nguoiGiu && !laCuaToi;
  if (nguoiKhacGiu) kq.giu = `${c.assigned_to_ten || "Đồng nghiệp"} đang tiếp quản`;
  // Mọi hành động xử lý đều đòi `hoi_thoai.nhan` ở máy chủ.
  if (!co("hoi_thoai.nhan")) return kq;
  // Hội thoại đã đóng (`closed`, khác `resolved`): Backend không cho tiếp quản hay mở lại.
  if (c.state === "closed" || c.status === "closed") return kq;
  const quanLy = co("hoi_thoai.xem_tat_ca");
  const giaoDuoc = !!(ng && ng.giaoDuoc);
  // AI chỉ hợp lệ khi không phải hội thoại nhóm, công tắc toàn cục bật và AI của kênh bật.
  const coAi = !laNhom(c) && !(ng && ng.aiBat === false) && c.account_agent_bat !== false;
  const ds = [];
  if (c.state === "resolved") {
    ds.push(HANH_DONG_HT.moLai);
  } else if (laCuaToi) {
    ds.push(HANH_DONG_HT.giaiQuyet);
    if (giaoDuoc) ds.push(HANH_DONG_HT.giao);
    if (coAi) ds.push(HANH_DONG_HT.ketThuc);
  } else if (nguoiKhacGiu) {
    // Hội thoại đồng nghiệp đang tiếp quản: chỉ người có quyền quản lý kênh/toàn bộ mới can thiệp.
    if (giaoDuoc) ds.push(HANH_DONG_HT.giao);
    if (quanLy && coAi) ds.push(HANH_DONG_HT.ketThuc);
    if (quanLy) ds.push(HANH_DONG_HT.giaiQuyet);
  } else if (c.status === "escalated" || c.mode === "human") {
    // Chờ nhân viên tiếp quản (chưa ai nhận).
    ds.push(HANH_DONG_HT.tiepQuanCho);
    if (giaoDuoc) ds.push(HANH_DONG_HT.phanCong);
  } else if (c.mode === "assist" || c.status === "assist") {
    // AI gợi ý – Chờ duyệt: giữ nghiệp vụ hiện tại (tiếp quản; bản nháp duyệt trực tiếp trên tin).
    ds.push(HANH_DONG_HT.tiepQuan);
    if (coAi) ds.push(HANH_DONG_HT.tuTraLoi);
    if (giaoDuoc) ds.push(HANH_DONG_HT.phanCong);
    ds.push(HANH_DONG_HT.giaiQuyet);
  } else {
    // AI đang phụ trách: nhân viên chủ động tiếp quản hoặc phân công nhân viên (nếu có quyền).
    ds.push(HANH_DONG_HT.tiepQuan);
    if (giaoDuoc) ds.push(HANH_DONG_HT.phanCong);
  }
  kq.chinh = ds[0] || null;
  kq.them = ds.slice(1);
  return kq;
}

function _nutHanhDong(a, trongMenu, dangTai) {
  const lopChinh = a.lop || "btn--primary";
  const lop = trongMenu ? "hd-them__muc" : `btn btn--sm ${lopChinh}`;
  const noiDung = trongMenu
    ? `<span class="hd-them__ten">${esc(a.nhan)}</span>${a.goi_y ? `<span class="hd-them__goiy">${esc(a.goi_y)}</span>` : ""}`
    : esc(a.nhan);
  return `<button type="button" class="${lop}" id="${a.id}" title="${esc(a.goi_y)}"
    ${a.che_do ? `data-chedo="${a.che_do}"` : ""} ${trongMenu ? 'role="menuitem"' : ""}
    ${dangTai ? "disabled" : ""}>${noiDung}</button>`;
}

/* Split button (Phương án A — BA-HT-01): nút hành động chính + mũi tên dropdown
 * liền mạch; không hiển thị dropdown khi không có hành động phụ hợp lệ.
 * Trạng thái hội thoại đã chuyển xuống ngay dưới tên khách hàng trong `veThanhThongTin`. */
function veHanhDongXuLy(c, hd) {
  const mo = state.moHanhDong === String(c.id);
  const dangTai = state.dangXuLyHT === String(c.id);
  const iconMui = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`;
  const chinhHtml = hd.chinh ? _nutHanhDong(hd.chinh, false, dangTai) : "";
  const lopChinh = hd.chinh ? (hd.chinh.lop || "btn--primary") : "btn--ghost";
  const themHtml = hd.them.length ? `<details class="hd-them" data-hd-them="${esc(c.id)}" ${mo && !dangTai ? "open" : ""}>
      <summary class="btn btn--sm ${lopChinh} hd-split__mui" aria-label="Hành động khác" title="Hành động khác" ${dangTai ? 'aria-disabled="true"' : ""}>${iconMui}</summary>
      <div class="hd-them__menu" role="menu">${hd.them.map((a) => _nutHanhDong(a, true, dangTai)).join("")}</div>
    </details>` : "";
  if (!chinhHtml && !themHtml) return "";
  const nhomNut = (hd.chinh && hd.them.length)
    ? `<span class="hd-split${dangTai ? " is-loading" : ""}" role="group" aria-label="Nhóm thao tác xử lý">${chinhHtml}${themHtml}</span>`
    : `${chinhHtml}${themHtml}`;
  return `<span class="hd${dangTai ? " is-loading" : ""}" aria-label="Hành động xử lý">
    ${nhomNut}
  </span>`;
}

const ICON_C360 = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
  stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
  <circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>`;

/* Đầu khung chi tiết. Trạng thái (chấm màu đồng bộ Compact Inbox) nằm ngay bên
 * phải tên khách hàng trên cùng một hàng; hàng dưới giữ nguyên nhãn và + Việc.
 * Customer 360 không hiện cho NHÓM (mục 9.7). Dấu "Nhóm" không lặp ở đây (UX-09-01). */
function veThanhThongTin(c, hd) {
  const tt = typeof trangThaiChamHT === "function" ? trangThaiChamHT(c, state && state.toiId) : null;
  const trangThaiHtml = tt
    ? `<span class="convo__tt" role="status"><span class="conv-dot conv-dot--${tt.lop}" aria-hidden="true"></span><span class="convo__tt-ten">${esc(tt.ten)}</span></span>`
    : "";
  const ten = c.customer_name || "Khách";
  return `<div class="convo__title">
      <button type="button" class="btn btn--sm btn--ghost convo__back-btn" id="btn-convo-back"
        title="Quay lại danh sách hội thoại" aria-label="Quay lại danh sách hội thoại">← Quay lại</button>
      <div class="convo__danh">
        <div class="convo__ten">
          <span class="convo__name" title="${esc(ten)}">${esc(ten)}</span>
          ${trangThaiHtml}
        </div>
        <div class="nhanbar">${nhanHoiThoaiHtml(c)}
          ${state.toiQuyen && state.toiQuyen.has("cong_viec.sua")
      ? `<button type="button" class="btn btn--sm btn--ghost" id="btn-tao-viec-ht"
                title="Tạo công việc gắn với hội thoại và khách này">+ Việc</button>` : ""}</div>
      </div>
      <span class="convo__spacer"></span>
      ${c.contact_id && !laNhom(c) && (!state.toiQuyen || state.toiQuyen.has("khach.doc")) ? `<button type="button" class="btn btn--sm btn--icon" id="open-contact"
        data-contact="${c.contact_id}" title="Customer 360" aria-label="Mở Customer 360">${ICON_C360}</button>` : ""}
      ${veHanhDongXuLy(c, hd)}
      <button type="button" class="btn btn--sm btn--ghost" id="btn-chitiet-ht"
        aria-expanded="${state.moChiTietHT === String(c.id) ? "true" : "false"}">Chi tiết</button>
    </div>`;
}

document.addEventListener("toggle", (ev) => {
  const d = ev.target;
  if (!(d.dataset && d.dataset.hdThem)) return;
  if (d.open) state.moHanhDong = d.dataset.hdThem;
  else if (state.moHanhDong === d.dataset.hdThem) state.moHanhDong = null;
}, true);

/* <details> không tự đóng khi bấm ra ngoài hay chọn một mục — như mọi menu
 * khác thì phải đóng, không thì menu treo đè lên luồng tin. */
document.addEventListener("click", (ev) => {
  $$(".hd-them[open]").forEach((d) => {
    if (!d.contains(ev.target) || ev.target.closest(".hd-them__muc")) d.open = false;
  });
});

/* ---------------- Trình nghe hành động xử lý ----------------
 * Ủy quyền ở document: panel dựng lại mỗi lần làm mới, gắn vào từng nút là
 * gắn lại mãi. `state.convDangMo` là hội thoại đang vẽ (03-hoi-thoai.js). */
function _datDangXuLyHT(id, bat) {
  state.dangXuLyHT = bat ? String(id) : null;
  const hd = $("#convdetail .hd");
  if (!hd) return;
  hd.classList.toggle("is-loading", !!bat);
  hd.querySelector(".hd-split")?.classList.toggle("is-loading", !!bat);
  hd.querySelectorAll("button").forEach((b) => { b.disabled = !!bat; });
}

async function _goiHanhDong(duong, than, xong) {
  const c = state.convDangMo;
  if (!c || state.dangXuLyHT) return;
  state.moHanhDong = null;
  _datDangXuLyHT(c.id, true);
  let xongApi = false;
  try {
    const r = await api(`/inbox/conversations/${c.id}/${duong}`, {
      method: "POST",
      body: than ? JSON.stringify({ expected_version: c.version || 1, ...than }) : undefined,
    });
    xongApi = true;
    _datDangXuLyHT(c.id, false);
    xong(r);
    refresh();
  } catch (e) { toast(e.message, true); }
  finally { if (!xongApi) _datDangXuLyHT(c.id, false); }
}

document.addEventListener("click", (ev) => {
  if (ev.target.closest("#btn-take")) {
    _goiHanhDong("takeover", { reason: "Nhân viên nhận xử lý" },
      () => toast("Bạn đang tiếp quản hội thoại này. AI đã dừng trả lời."));
  } else if (ev.target.closest("#btn-release")) {
    _goiHanhDong("release", { reason: "Nhân viên trả hội thoại về AI" }, (r) => {
      /* `ghi_chu` = đã bật agent trong CSDL nhưng CHƯA giành lại quyền từ
       * Meta (Messenger) — agent bật mà câm. Phải hiện thành lỗi, không
       * được nuốt sau một toast xanh. */
      if (r && r.ghi_chu) toast(r.ghi_chu, true);
      else toast("Đã trả hội thoại về AI (chế độ gợi ý).");
    });
  } else if (ev.target.closest("#btn-chedo")) {
    /* Trả hội thoại VỀ cho agent, hoặc bắt duyệt trước khi gửi. Không có
     * nút này thì hội thoại rơi xuống "Chờ duyệt" là kẹt ở đó vĩnh viễn —
     * chỉ có nút đi xuống, không có nút đi lên. */
    const sang = ev.target.closest("#btn-chedo").dataset.chedo;
    _goiHanhDong("che-do", {
      che_do: sang,
      reason: sang === "auto" ? "Người trực trả hội thoại về cho agent" : "Người trực bật duyệt trước khi gửi",
    }, () => toast(sang === "auto" ? "Agent sẽ tự trả lời hội thoại này." : "Từ giờ AI soạn xong sẽ chờ bạn duyệt."));
  } else if (ev.target.closest("#btn-mo-lai")) {
    _goiHanhDong("mo-lai", null, (r) =>
      toast(r && r.da_mo ? "Đã mở lại hội thoại." : "Hội thoại đã mở từ trước."));
  }
});

/* ---------------- Ghi chú nội bộ trong ô soạn tin (mục 6.6) ----------------
 *
 * Ô soạn có HAI kiểu: "Trả lời khách" và "Ghi chú nội bộ". Kiểu ghi chú
 * KHÔNG BAO GIỜ đi qua đường gửi tin (`/send`, `/send-file`): chỉ gọi
 * `/inbox/conversations/{id}/ghi-chu`, và route ấy không đụng outbox.
 *
 * Kiểu soạn và BẢN NHÁP nhớ theo từng hội thoại, và bản nháp tách riêng
 * cho từng kiểu. Chung một bản nháp là lỗi nguy hiểm nhất ở đây: gõ ghi chú
 * "khách này hay bom hàng", lỡ bấm sang "Trả lời khách", Enter — câu ấy đi
 * thẳng tới khách. */
function dangGhiChu(id) {
  if (typeof state !== "undefined" && state.toiQuyen) {
    if (!state.toiQuyen.has("hoi_thoai.ghi_chu")) return false;
    if (!state.toiQuyen.has("hoi_thoai.tra_loi")) return true;
  }
  return !!(state.soanGhiChu && state.soanGhiChu[id]);
}

function khoaNhap(id) {
  return dangGhiChu(id) ? `${id}:ghichu` : String(id);
}

async function guiTuKhungSoan(id, text, laGhiChu) {
  if (typeof state !== "undefined" && state.toiQuyen) {
    if (laGhiChu && !state.toiQuyen.has("hoi_thoai.ghi_chu")) {
      throw new Error("Bạn không có quyền ghi chú nội bộ.");
    }
    if (!laGhiChu && !state.toiQuyen.has("hoi_thoai.tra_loi")) {
      throw new Error("Bạn không có quyền trả lời khách.");
    }
  }
  if (laGhiChu) {
    await api(`/inbox/conversations/${id}/ghi-chu`, {
      method: "POST", body: JSON.stringify({ noi_dung: text }),
    });
    return { ok: true, ghi_chu: true };
  }
  return api(`/conversations/${id}/send`, {
    method: "POST", body: JSON.stringify({ text }),
  });
}

document.addEventListener("click", (ev) => {
  const nut = ev.target.closest("[data-soan]");
  if (!nut || !state.openConv) return;
  if (state.toiQuyen) {
    if (nut.dataset.soan === "ghichu" && !state.toiQuyen.has("hoi_thoai.ghi_chu")) return;
    if (nut.dataset.soan === "tra_loi" && !state.toiQuyen.has("hoi_thoai.tra_loi")) return;
  }
  const id = state.openConv;
  state.soanGhiChu = state.soanGhiChu || {};
  state.soanGhiChu[id] = nut.dataset.soan === "ghichu";
  state.soanVuaDoi = true;
  loadThread(id);
});

/* Trộn ghi chú vào luồng tin theo THỜI GIAN. Ghi chú để riêng một hộp gấp
 * ở đầu hội thoại thì người đọc phải tự ghép "ghi chú này viết lúc khách
 * đang nói gì" — mà đó chính là ngữ cảnh làm ghi chú có nghĩa. */
function xenGhiChu(tin, ghiChu, deXuat) {
  const ds = (tin || []).map((m, i) => ({ loai: "tin", luc: m.created_at, thu_tu: i, m }));
  (ghiChu || []).forEach((g, i) => ds.push({ loai: "ghichu", luc: g.tao_luc, thu_tu: 1e6 + i, g }));
  (deXuat || []).forEach((d, i) => ds.push({ loai: "dexuat", luc: d.tao_luc, thu_tu: 2e6 + i, d }));
  const ms = (x) => { const t = Date.parse(x.luc || ""); return Number.isNaN(t) ? 0 : t; };
  return ds.sort((a, b) => ms(a) - ms(b) || a.thu_tu - b.thu_tu);
}

function veGhiChuTrongLuong(g) {
  return `<div class="msg msg--ghichu" role="note" aria-label="Ghi chú nội bộ">
    <div class="msg__bubble"><span class="msg__ghichu-nhan">Ghi chú nội bộ · khách không thấy</span>${esc(g.noi_dung)}</div>
    <div class="msg__meta"><span>${esc([gioTin(g.tao_luc), g.nguoi || "Nhân viên"].filter(Boolean).join(" · "))}</span></div>
  </div>`;
}

/* Hai thẻ chọn kiểu soạn. Người không có `hoi_thoai.ghi_chu` chỉ có một
 * kiểu — không vẽ thẻ nào, để khỏi mời một 403. */
function veCheDoSoan(id, ghiChuDuoc) {
  if (!ghiChuDuoc) return "";
  const traLoiDuoc = !(typeof state !== "undefined" && state.toiQuyen) || state.toiQuyen.has("hoi_thoai.tra_loi");
  const ghi = dangGhiChu(id);
  const the = (ma, nhan, bat) => `<button type="button" role="tab" class="soan__tab${bat ? " is-on" : ""}"
    aria-selected="${bat ? "true" : "false"}" data-soan="${ma}">${nhan}</button>`;
  if (!traLoiDuoc) {
    return `<div class="soan__che-do" role="tablist" aria-label="Kiểu soạn">
      ${the("ghichu", "Ghi chú nội bộ", true)}
    </div>`;
  }
  return `<div class="soan__che-do" role="tablist" aria-label="Kiểu soạn">
    ${the("tra_loi", "Trả lời khách", !ghi)}${the("ghichu", "Ghi chú nội bộ", ghi)}
  </div>`;
}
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
/* ---------------- Customer 360: Chi tiết 5 tab & Chống giật polling (BA-KH-01) ---------------- */

const KH_TABS = [
  { id: "tong_quan", nhan: "Tổng quan" },
  { id: "hoi_thoai", nhan: "Hội thoại" },
  { id: "don_hang", nhan: "Đơn hàng" },
  { id: "lich_su", nhan: "Lịch sử" },
  { id: "rieng_tu", nhan: "Quyền riêng tư" },
];

const KH_TRANG_THAI = {
  active: "Đang hoạt động",
  merged: "Đã hợp nhất",
  deleted: "Đã xóa",
};

const KH_AI_NGUON = {
  hanh_dong: "Từ hành động AI",
  don_hang: "Từ đơn hàng",
  khach_noi: "Khách cung cấp",
  agent_ghi: "AI ghi nhận",
};

const KH_CONSENT_NHAN = {
  granted: "Đồng ý",
  denied: "Từ chối",
  withdrawn: "Rút lại",
};

const KH_RT_TRANG_THAI = {
  pending_approval: "Chờ phê duyệt",
  approved: "Đã duyệt",
  completed: "Đã thực hiện",
  rejected: "Từ chối",
  failed: "Lỗi thực hiện",
};

function _veTabTongQuan(contact) {
  const coGiao = state.toiQuyen.has("khach.giao");
  const coSua = state.toiQuyen.has("khach.sua");
  const points = (contact.contact_points || []).map((point) => {
    const tenNenTang = typeof tenKenhTiepNhan === "function"
      ? tenKenhTiepNhan(point.channel, point.nen_tang_chuan || point.nen_tang, point.conv_channel)
      : point.channel;
    const tenKhachKenh = point.platform_name || point.handle || point.external_user_id || contact.display_name || "Khách";
    const phu = [tenNenTang, point.account_name, point.handle && point.handle !== tenKhachKenh ? point.handle : ""]
      .filter(Boolean).join(" · ");
    return `<div class="identity-card kh-id-card">
      <div class="kh-id-card__main">
        <b>${esc(tenKhachKenh)}</b>
        <small>${esc(phu)}</small>
      </div>
      <span>${clock(point.last_seen)}</span>
    </div>`;
  }).join("");

  const aiMem = contact.an_noi_dung
    ? '<p class="kh-empty">Thông tin AI ghi nhớ đang ẩn theo mức tầm nhìn khách hàng.</p>'
    : (contact.ai_memory || []).length
      ? `<div class="kh-mem-list">${contact.ai_memory.map((m) => `
          <div class="kh-mem-item">
            <p>${esc(m.noi_dung)}</p>
            <small>${esc(KH_AI_NGUON[m.nguon] || m.nguon)} · ${esc(typeof tenKenhTiepNhan === "function" ? tenKenhTiepNhan(m.channel, m.nen_tang_chuan) : (m.channel || ""))}${m.luc ? ` · ${clock(m.luc)}` : ""}</small>
          </div>`).join("")}</div>`
      : '<p class="kh-empty">AI chưa ghi nhớ thông tin nào về khách hàng này.</p>';

  const notes = contact.an_noi_dung
    ? '<p class="kh-empty">Ghi chú nội bộ đang ẩn theo mức tầm nhìn khách hàng.</p>'
    : (contact.notes || []).length
      ? `<div class="contact-notes">${contact.notes.map((note) => `
          <article class="contact-note"><p>${esc(note.body)}</p>
          <small>${note.visibility === "manager" ? "Quản lý" : "Cả đội"} · ${clock(note.created_at)}</small></article>`).join("")}</div>`
      : '<p class="kh-empty">Chưa có ghi chú nội bộ.</p>';

  return `
    <div class="profile-grid kh-grid">
      <div><span>Người phụ trách</span>
        <div class="kh-owner-box">${chuKhach(contact)}${coGiao
          ? ` <button type="button" class="btn btn--sm btn--ghost" data-contact-giao="${esc(contact.id)}" data-chu="${esc(contact.owner_ten_dang_nhap || "")}">Phân công</button>`
          : ""}</div>
      </div>
      <div><span>Lần đầu tương tác</span><b>${clock(contact.first_seen)}</b></div>
      <div><span>Tương tác gần nhất</span><b>${clock(contact.last_seen)}</b></div>
      <div><span>Trạng thái</span><b>${esc(KH_TRANG_THAI[contact.status] || contact.status)}</b></div>
    </div>
    <section class="kh-sec">${nhanKhachHtml(contact)}</section>
    ${oTruongKhach(contact)}
    <section class="kh-sec"><h3 class="subhead">Kênh liên hệ</h3>
      ${points ? `<div class="identity-grid">${points}</div>` : '<p class="kh-empty">Chưa có kênh liên hệ.</p>'}</section>
    <section class="kh-sec"><h3 class="subhead">Thông tin AI ghi nhớ</h3>${aiMem}</section>
    <section class="kh-sec"><h3 class="subhead">Ghi chú nội bộ</h3>
      ${notes}
      ${coSua && !contact.an_noi_dung ? `<form id="contact-note-form" class="note-form">
        <textarea name="body" maxlength="5000" required placeholder="Thông tin cần bàn giao cho đội chăm sóc…"></textarea>
        <div class="kh-note-act">
          <select name="visibility" aria-label="Ai đọc được ghi chú này"><option value="team">Cả đội</option><option value="manager">Quản lý</option></select>
          <button class="btn btn--sm" type="submit">Lưu ghi chú</button>
        </div></form>` : ""}
    </section>`;
}

function _veTabHoiThoai(contact) {
  const ds = contact.conversations || [];
  if (!ds.length) return '<p class="empty">Khách hàng chưa có hội thoại nào trong phạm vi kênh của bạn.</p>';
  return `<div class="timeline kh-conv-list">${ds.map((conv) => {
    const kenh = typeof tenKenhTiepNhan === "function"
      ? tenKenhTiepNhan(conv.channel, conv.nen_tang_chuan || conv.nen_tang, conv.conv_channel)
      : conv.channel;
    const convTt = conv.co_ban_nhap_cho_duyet
      ? { ...conv, last_role: "agent", last_delivery_status: "draft" }
      : conv;
    const tt = typeof trangThaiChamHT === "function"
      ? trangThaiChamHT(convTt, state && state.toiId)
      : { lop: "ai", ten: conv.status || "Mở" };
    return `<button class="timeline-item kh-conv-item" type="button" data-open-conv="${esc(conv.id)}">
      <span class="kh-conv-item__main">
        <span class="kh-conv-item__kenh">${esc(kenh)}${conv.account_name ? ` · <small>${esc(conv.account_name)}</small>` : ""}</span>
        <span class="convo__tt" title="${esc(tt.ten)}"><span class="conv-dot conv-dot--${esc(tt.lop)}" aria-hidden="true"></span><span>${esc(tt.ten)}</span></span>
      </span>
      <span class="kh-conv-item__right">
        <time>${clock(conv.updated_at)}</time>
        <span class="kh-link">Mở hội thoại →</span>
      </span>
    </button>`;
  }).join("")}</div>`;
}

function _veTabDonHang(contact) {
  if (contact.an_noi_dung) {
    return '<p class="empty">Đơn hàng đang ẩn theo mức tầm nhìn khách hàng.</p>';
  }
  if (contact.can_view_orders === false) {
    return '<p class="empty">Bạn không có quyền xem đơn hàng (cần quyền <code>don.doc</code>).</p>';
  }
  const ds = contact.orders || [];
  if (!ds.length) return '<p class="empty">Chưa có đơn hàng nào liên kết từ hội thoại của khách hàng này.</p>';
  return `<div class="bang-cuon"><table class="bang kh-don-bang">
    <thead><tr><th>Mã đơn</th><th>Ngày đặt</th><th>Giá trị</th><th>Trạng thái đơn</th><th>Vận chuyển</th><th></th></tr></thead>
    <tbody>${ds.map((o) => {
      const ttDon = (typeof ORDER_LABEL !== "undefined" && ORDER_LABEL[o.trang_thai]) || o.trang_thai || "—";
      const ttVc = (o.trang_thai_giao_hang && typeof NHAN_GIAO !== "undefined" && NHAN_GIAO[o.trang_thai_giao_hang])
        || (o.van_don_trang_thai_yeucau && typeof VAN_DON_YEU_CAU_LABEL !== "undefined" && VAN_DON_YEU_CAU_LABEL[o.van_don_trang_thai_yeucau])
        || "Chưa tạo vận đơn";
      const tien = typeof vnd === "function" ? vnd(o.tong_tien) : `${Number(o.tong_tien || 0).toLocaleString("vi-VN")}đ`;
      return `<tr>
        <td><b>${esc(o.ma_don)}</b></td>
        <td>${clock(o.created_at)}</td>
        <td>${esc(tien)}</td>
        <td><span class="pill">${esc(ttDon)}</span></td>
        <td>${esc(ttVc)}</td>
        <td><button type="button" class="btn btn--sm btn--ghost" data-open-order="${esc(o.id)}">Chi tiết</button></td>
      </tr>`;
    }).join("")}</tbody></table></div>`;
}

function _veTabLichSu(id) {
  const st = (state.khachLichSu || {})[id];
  if (!st || st.dangTai) return '<p class="kh-empty">Đang tải lịch sử khách hàng…</p>';
  if (st.loi) return `<p class="kh-err" role="alert">Không tải được lịch sử: ${esc(st.loi)}</p>`;
  const ds = st.su_kien || [];
  if (!ds.length) return '<p class="kh-empty">Chưa có sự kiện phân công, hợp nhất hoặc cập nhật nào.</p>';
  const loaiNhan = { phan_cong: "Phân công", hop_nhat: "Hợp nhất", cap_nhat: "Cập nhật" };
  return `<div class="kh-timeline">${ds.map((ev) => `
    <article class="contact-note kh-tl-item">
      <div class="kh-tl-item__head">
        <span class="pill">${esc(loaiNhan[ev.loai] || ev.loai)}</span>
        <b>${esc(ev.tieu_de)}</b>
        <time>${clock(ev.luc)}</time>
      </div>
      ${ev.mo_ta ? `<p>${esc(ev.mo_ta)}</p>` : ""}
      <div class="kh-tl-item__foot">
        <small>${esc(ev.nguoi_thuc_hien || "Hệ thống")}</small>
        ${ev.can_undo && ev.merge_id
          ? `<button type="button" class="btn btn--sm btn--ghost" data-merge-undo="${esc(ev.merge_id)}">Hoàn tác gộp</button>`
          : ""}
      </div>
    </article>`).join("")}</div>`;
}

function _veTabRiengTu(contact) {
  const coSua = state.toiQuyen.has("khach.sua");
  const coXoa = state.toiQuyen.has("khach.xoa");
  const consents = (contact.consents || []).map((consent) => `
    <span class="consent consent--${esc(consent.status)}">${esc(consent.purpose)} · ${esc(KH_CONSENT_NHAN[consent.status] || consent.status)}${consent.source ? ` (${esc(consent.source)})` : ""}</span>`).join("");
  const jobs = (contact.retention_jobs || []).map((j) => `
    <article class="contact-note">
      <p><b>${esc(j.kind)}</b> · ${esc(KH_RT_TRANG_THAI[j.status] || j.status)}${j.dry_run ? " (kiểm đếm)" : ""}</p>
      <small>${esc(j.reason || "")} · ${clock(j.requested_at)}</small>
    </article>`).join("");
  return `
    <div class="profile-grid kh-grid">
      <div><span>Quyền xem dữ liệu cá nhân</span><b>${contact.pii_masked ? "Đang ẩn theo quyền" : "Được phép xem dữ liệu cá nhân"}</b></div>
      <div><span>Phiên bản hồ sơ</span><b>v${esc(String(contact.version || 1))}</b></div>
      <div><span>Trạng thái hồ sơ</span><b>${esc(KH_TRANG_THAI[contact.status] || contact.status)}</b></div>
      <div><span>Lần cập nhật đầu</span><b>${clock(contact.first_seen)}</b></div>
    </div>
    <section class="kh-sec">
      <h3 class="subhead">Sự đồng ý sử dụng dữ liệu</h3>
      ${consents ? `<div class="consent-row">${consents}</div>` : '<p class="kh-empty">Chưa ghi nhận sự đồng ý nào.</p>'}
      ${coSua ? `<form id="contact-consent-form" class="consent-form">
        <input name="purpose" maxlength="80" required placeholder="Mục đích, ví dụ: chăm sóc đơn hàng">
        <select name="status" aria-label="Trạng thái đồng ý"><option value="granted">Đồng ý</option><option value="denied">Từ chối</option><option value="withdrawn">Rút lại</option></select>
        <input name="source" maxlength="300" required placeholder="Nguồn bằng chứng">
        <button class="btn btn--sm" type="submit">Ghi nhận</button>
      </form>` : ""}
    </section>
    <section class="kh-sec">
      <h3 class="subhead">Kiểm đếm & yêu cầu xử lý dữ liệu cá nhân</h3>
      ${coXoa
        ? `<div class="inline-action"><button type="button" class="btn btn--sm" data-contact-rt="${esc(contact.id)}">Kiểm đếm dữ liệu sẽ xóa</button>
           <span class="panel__note">Thực hiện theo quy trình phê duyệt hai người (Luật Bảo vệ dữ liệu cá nhân).</span></div>`
        : '<p class="kh-empty">Bạn không có quyền gửi yêu cầu xử lý xóa dữ liệu cá nhân (cần quyền <code>khach.xoa</code>).</p>'}
      ${jobs ? `<div class="contact-notes kh-rt-list">${jobs}</div>` : ""}
    </section>`;
}

function _htmlChiTietKhach(contact, tab) {
  const id = String(contact.id);
  const coGiao = state.toiQuyen.has("khach.giao");
  const coGop = state.toiQuyen.has("khach.gop");
  const coXoa = state.toiQuyen.has("khach.xoa");
  const menuItems = [
    coGiao ? `<button type="button" class="kh-menu__item" id="contact-giao" data-contact-giao="${esc(id)}" data-chu="${esc(contact.owner_ten_dang_nhap || "")}">Phân công / Thu hồi</button>` : "",
    coGop ? `<button type="button" class="kh-menu__item" data-contact-gop="${esc(id)}">Gộp với khách khác</button>` : "",
    coXoa ? `<button type="button" class="kh-menu__item" data-contact-rt="${esc(id)}">Kiểm đếm dữ liệu sẽ xóa</button>` : "",
  ].filter(Boolean).join("");

  const soHoiThoai = (contact.conversations || []).length;
  const soDon = contact.can_view_orders ? (contact.orders || []).length : 0;
  const tabBar = `<div class="tabbar kh-tabs" role="tablist" aria-label="Chi tiết khách hàng">${KH_TABS.map((t) => {
    const dem = t.id === "hoi_thoai" && soHoiThoai ? ` (${soHoiThoai})`
      : t.id === "don_hang" && soDon ? ` (${soDon})` : "";
    const on = tab === t.id;
    return `<button type="button" class="tabbar__nut${on ? " is-on" : ""}" role="tab" aria-selected="${on ? "true" : "false"}" data-khtab="${t.id}">${esc(t.nhan)}${dem}</button>`;
  }).join("")}</div>`;

  const noiDung = tab === "hoi_thoai" ? _veTabHoiThoai(contact)
    : tab === "don_hang" ? _veTabDonHang(contact)
    : tab === "lich_su" ? _veTabLichSu(id)
    : tab === "rieng_tu" ? _veTabRiengTu(contact)
    : _veTabTongQuan(contact);

  return `
    <div class="kh-sticky-top">
      <div class="profile-head kh-head">
        <span class="avatar avatar--lg">${esc(_chuVietTat(contact.display_name))}</span>
        <div class="kh-head__info">
          <h2>${esc(contact.display_name || "Khách")}</h2>
          <p>${esc(contact.phone || "Chưa có số điện thoại")} · ${esc(contact.email || "Chưa có email")}</p>
        </div>
        ${menuItems ? `<div class="kh-head__right"><details class="kh-menu"><summary class="btn btn--sm">Thao tác ▾</summary><div class="kh-menu__box">${menuItems}</div></details></div>` : ""}
      </div>
      ${tabBar}
    </div>
    <div class="kh-tab-body" role="tabpanel">${noiDung}</div>`;
}

async function _taiLichSuKhach(id, batBuoc = false) {
  state.khachLichSu = state.khachLichSu || {};
  const cu = state.khachLichSu[id];
  if (cu && !cu.loi && !batBuoc) return;
  state.khachLichSu[id] = { dangTai: true, su_kien: cu ? cu.su_kien : [], loi: "" };
  try {
    const r = await api(`/contacts/${id}/lich-su`);
    state.khachLichSu[id] = { dangTai: false, su_kien: r.su_kien || [], loi: "" };
  } catch (e) {
    state.khachLichSu[id] = { dangTai: false, su_kien: [], loi: e.message || "Lỗi tải lịch sử" };
  }
  if (state.openContact === id && state.contactTab === "lich_su" && state.contactData?.id === id) {
    _veChiTietKhach(state.contactData, true);
  }
}

function _veChiTietKhach(contact, epVe = false) {
  const oGoc = $("#contactdetail");
  if (!oGoc || !contact) return;
  const id = String(contact.id);
  const tab = KH_TABS.some((t) => t.id === state.contactTab) ? state.contactTab : "tong_quan";
  state.contactTab = tab;
  const lsData = tab === "lich_su" ? (state.khachLichSu || {})[id] : null;
  const sig = JSON.stringify({
    c: contact, tab, tr: truongKhach.ds,
    q: [...(state.toiQuyen || [])].sort(), ls: lsData,
  });
  if (!epVe && oGoc.dataset.contactId === id && oGoc.dataset.contactSig === sig) return;
  const bodyCu = oGoc.querySelector(".kh-tab-body");
  const cuonCu = bodyCu ? bodyCu.scrollTop : oGoc.scrollTop;
  const dangGo = _luuDangGo(oGoc);
  oGoc.innerHTML = _htmlChiTietKhach(contact, tab);
  oGoc.dataset.contactId = id;
  oGoc.dataset.contactSig = sig;
  _traDangGo(oGoc, dangGo);
  const bodyMoi = oGoc.querySelector(".kh-tab-body");
  if (bodyMoi) bodyMoi.scrollTop = cuonCu;
  else oGoc.scrollTop = cuonCu;
  _ganFormChiTietKhach(id);
}

function _ganFormChiTietKhach(id) {
  $("#contact-truong-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const gia_tri = {};
    $$("[data-tk]", ev.currentTarget).forEach((o) => {
      gia_tri[o.dataset.tk] = o.type === "checkbox" ? o.checked : o.value;
    });
    const daGom = new Set();
    $$("[data-tk-nhieu]", ev.currentTarget).forEach((o) => {
      const ma = o.dataset.tkNhieu;
      if (!daGom.has(ma)) { gia_tri[ma] = []; daGom.add(ma); }
      if (o.checked) gia_tri[ma].push(o.value);
    });
    try {
      await api(`/contacts/${id}/truong`, { method: "PUT", body: JSON.stringify({ gia_tri }) });
      toast("Đã lưu thông tin thêm.");
      state.khachLichSu = {};
      await loadContactDetail(id);
    } catch (e) { toast(e.message, true); }
  });
  $("#contact-note-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    values.body = String(values.body || "").trim();
    if (!values.body) return;
    try {
      await api(`/contacts/${id}/notes`, { method: "POST", body: JSON.stringify(values) });
      toast("Đã lưu ghi chú nội bộ.");
      form.reset();
      state.khachLichSu = {};
      await loadContactDetail(id);
    } catch (error) { toast(error.message, true); }
  });
  $("#contact-consent-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    const purpose = String(values.purpose || "").trim();
    if (!purpose) return;
    try {
      await api(`/contacts/${id}/consents/${encodeURIComponent(purpose)}`, {
        method: "PUT",
        body: JSON.stringify({
          status: values.status,
          source: String(values.source || "").trim(),
          evidence: { captured_via: "dashboard" },
        }),
      });
      toast("Đã cập nhật consent và nhật ký kiểm toán.");
      form.reset();
      state.khachLichSu = {};
      await loadContactDetail(id);
    } catch (error) { toast(error.message, true); }
  });
}

async function loadContactDetail(id) {
  const detailSeq = (state.contactDetailSeq = (state.contactDetailSeq || 0) + 1);
  let contact;
  try { contact = await api(`/contacts/${id}`); }
  catch (e) {
    if (detailSeq !== state.contactDetailSeq || state.view !== "khachhang") return;
    const oLoi = $("#contactdetail");
    if (oLoi) {
      oLoi.dataset.contactId = "";
      oLoi.dataset.contactSig = "";
      oLoi.innerHTML = `<p class="empty">${esc(e.message)}</p>`;
    }
    if (state.openContact === id && (e.ma === 404 || e.ma === 403 || e.ma === 422)) {
      state.openContact = null;
      toast(e.message, true);
      if (typeof _dongBoUrl === "function") _dongBoUrl("replace");
    }
    return;
  }
  if (detailSeq !== state.contactDetailSeq || state.openContact !== id || state.view !== "khachhang") return;
  state.contactData = contact;
  const oGoc = $("#contactdetail");
  if (!oGoc) return;
  const tab = KH_TABS.some((t) => t.id === state.contactTab) ? state.contactTab : "tong_quan";
  state.contactTab = tab;
  const lsData = tab === "lich_su" ? (state.khachLichSu || {})[String(id)] : null;
  const sig = JSON.stringify({
    c: contact, tab, tr: truongKhach.ds,
    q: [...(state.toiQuyen || [])].sort(), ls: lsData,
  });
  // Chống giật qua polling 6s: không đụng DOM khi dữ liệu và tab không thay đổi.
  if (oGoc.dataset.contactId === String(id) && oGoc.dataset.contactSig === sig) {
    if (tab === "lich_su" && !lsData) _taiLichSuKhach(String(id));
    return;
  }
  const cuonCu = oGoc.scrollTop;
  const dangGo = _luuDangGo(oGoc);
  oGoc.innerHTML = _htmlChiTietKhach(contact, tab);
  oGoc.dataset.contactId = String(id);
  oGoc.dataset.contactSig = sig;
  _traDangGo(oGoc, dangGo);
  oGoc.scrollTop = cuonCu;
  _ganFormChiTietKhach(id);
  $("#contact-note-form")?.addEventListener("reset", () => {});
  $("#contact-consent-form")?.addEventListener("reset", () => {});
  if (tab === "lich_su") _taiLichSuKhach(String(id));
}

/* Ủy quyền sự kiện click 1 lần trên #contactdetail (chuyển tab, thao tác, mở hội thoại/đơn). */
$("#contactdetail")?.addEventListener("click", (ev) => {
  const tabNut = ev.target.closest("[data-khtab]");
  if (tabNut && state.contactData) {
    const moi = tabNut.dataset.khtab;
    if (moi !== state.contactTab) {
      state.khachNhapTam = state.khachNhapTam || {};
      const oGoc = $("#contactdetail");
      const key = `${state.contactData.id}:${state.contactTab}`;
      state.khachNhapTam[key] = _luuDangGo(oGoc);
      state.contactTab = moi;
      _veChiTietKhach(state.contactData, true);
      const nhapCu = state.khachNhapTam[`${state.contactData.id}:${moi}`];
      if (nhapCu) _traDangGo(oGoc, nhapCu);
      if (moi === "lich_su") _taiLichSuKhach(String(state.contactData.id), true);
    }
    return;
  }
  const nutGiao = ev.target.closest("[data-contact-giao]");
  if (nutGiao) {
    nutGiao.closest("details")?.removeAttribute("open");
    giaoKhach(nutGiao.dataset.contactGiao, nutGiao.dataset.chu);
    return;
  }
  const nutGop = ev.target.closest("[data-contact-gop]");
  if (nutGop) {
    nutGop.closest("details")?.removeAttribute("open");
    _datCheDoKhach("gop", nutGop.dataset.contactGop);
    return;
  }
  const nutUndo = ev.target.closest("[data-merge-undo]");
  if (nutUndo) {
    _hoanTacGopNut(nutUndo);
    return;
  }
  const nutConv = ev.target.closest("[data-open-conv]");
  if (nutConv) {
    state.openConv = nutConv.dataset.openConv;
    doiMan("hoithoai");
    return;
  }
  const nutDon = ev.target.closest("[data-open-order]");
  if (nutDon) {
    const oid = nutDon.dataset.openOrder;
    doiMan("donhang");
    if (typeof dhTaiChiTiet === "function") dhTaiChiTiet(oid, true);
  }
});
/* ---------------- đơn hàng ---------------- */

/* Khớp `agent/core/tools.py::TRANG_THAI_DON`. Có test canh hai bên không
   trôi xa nhau — thiếu một nhãn ở đây thì dòng đơn hiện ra chữ kỹ thuật
   trần, thẻ xám, và người trực không hiểu đang nhìn cái gì. */
const ORDER_LABEL = {
  cho_duyet: "Chờ duyệt", da_chot: "Đã chốt", da_huy: "Đã huỷ",
  cho_dong_bo: "Chờ đồng bộ kho", da_giao: "Đã giao",
};
const ORDER_TONE = {
  cho_duyet: "duyet", da_chot: "chot", da_huy: "huy",
  cho_dong_bo: "duyet", da_giao: "chot",
};
/* Khớp `agent/shipping/models.InternalShippingStatus`. */
const NHAN_GIAO = {
  ready_to_pick: "chờ lấy hàng",
  delivering: "đang giao",
  delivered: "đã giao",
  delivery_failed: "giao thất bại",
  returning: "đang hoàn hàng",
  returned: "đã hoàn về",
  cancelled: "đã huỷ vận đơn",
};
const VAN_DON_DOI_SOAT_CHAN = new Set([
  "sending", "unknown_timeout", "reconciling", "manual_required",
]);
const VAN_DON_YEU_CAU_LABEL = {
  not_sent: "Chưa gửi hãng",
  sending: "Đang gửi GHN",
  confirmed: "Đã xác nhận",
  rejected: "Hãng từ chối",
  unknown_timeout: "Chờ đối soát GHN",
  reconciling: "Đang đối soát GHN",
  reconciled: "Đã đối soát",
  manual_required: "Cần xác nhận GHN thủ công",
};
const ERP_SHIP_LABEL = {
  not_required: "Chưa cần đồng bộ",
  pending: "Chờ đồng bộ ERP",
  processing: "Đang đồng bộ ERP",
  retry: "Đang thử lại ERP",
  synced: "Đã đồng bộ ERP",
  dead: "Lỗi đồng bộ ERP",
  skipped_cancelled: "Bỏ qua (ERP đã huỷ)",
};
const ERP_SHIP_TONE = {
  not_required: "plain",
  pending: "duyet",
  processing: "duyet",
  retry: "duyet",
  synced: "chot",
  dead: "huy",
  skipped_cancelled: "plain",
};
const vnd = (n) => Number(n || 0).toLocaleString("vi-VN") + "đ";

/* Thanh toán VietQR ẨN khỏi giao diện theo phiếu việc của chủ dự án
   (20.11.2026): giữ nguyên mã & API. */
const HIEN_VIETQR = false;

/* Trạng thái lọc, phân trang và ngăn chi tiết của module Đơn hàng. */
const dhState = {
  status: "all",
  q: "",
  channel: "all",
  thanh_toan: "all",
  van_chuyen: "all",
  tu_ngay: "",
  den_ngay: "",
  page: 1,
  pageSize: 20,
  items: [],
  openId: null,
  detail: null,
  tab: "tong_quan",
  quayVe: null,
  searchTimer: null,
  listRequest: 0,
  detailRequest: 0,
};

let VAN_CHUYEN = null;

function dhCoSua() {
  return !!(state.toiQuyen && state.toiQuyen.has("don.sua"));
}

function dhNganHep() {
  return window.matchMedia("(max-width: 1180px)").matches;
}

function dhFullTime(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString("vi-VN", {
      day: "2-digit", month: "2-digit", year: "numeric",
      hour: "2-digit", minute: "2-digit",
    });
  } catch { return String(iso); }
}

function dhCapFirst(s) {
  const t = String(s || "");
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : "";
}

function dhTinhTrang(o) {
  const cho_duyet = o.trang_thai === "cho_duyet";
  const cho_dong_bo = o.trang_thai === "cho_dong_bo";
  const xin_huy = !!(o.yeu_cau_huy_luc && o.trang_thai !== "da_huy" && o.trang_thai !== "da_giao");
  const doi_tra = !!(o.yeu_cau_doi_tra_luc && o.trang_thai !== "da_huy");
  const da_thu = Number(o.so_tien_da_thu || 0);
  const tong = Number(o.tong_tien || 0);
  const con_mo = o.trang_thai === "da_chot" || o.trang_thai === "cho_dong_bo";
  const tt_yc_vd = o.van_don_trang_thai_yeucau || "not_sent";
  const cho_doi_soat_vd = !o.ma_van_don && VAN_DON_DOI_SOAT_CHAN.has(tt_yc_vd);
  const tao_van_don = !!(VAN_CHUYEN && VAN_CHUYEN.that && o.trang_thai === "da_chot"
    && !o.ma_van_don && !xin_huy && !cho_doi_soat_vd);
  const erp_loi_vd = o.erp_van_chuyen_trang_thai === "dead" || o.erp_van_chuyen_trang_thai === "retry";
  const erp_retry_duoc = !!(o.erp_ma_don && o.ma_van_don
    && ["pending", "retry", "dead"].includes(o.erp_van_chuyen_trang_thai || ""));
  const ship_su_co = o.trang_thai_giao_hang === "delivery_failed" || o.trang_thai_giao_hang === "returning";
  const canh_bao_do = xin_huy || tt_yc_vd === "manual_required" || o.erp_van_chuyen_trang_thai === "dead"
    || o.trang_thai_giao_hang === "delivery_failed";
  const canh_bao_vang = cho_duyet || cho_dong_bo || cho_doi_soat_vd || doi_tra || ship_su_co || erp_loi_vd;
  return {
    cho_duyet, cho_dong_bo, xin_huy, doi_tra, da_thu, tong, con_mo,
    tt_yc_vd, cho_doi_soat_vd, tao_van_don, erp_loi_vd, erp_retry_duoc,
    ship_su_co, canh_bao_do, canh_bao_vang,
  };
}

function dhThanhToanBadge(o) {
  const da = Number(o.so_tien_da_thu || 0);
  const tong = Number(o.tong_tien || 0);
  if (da <= 0) return '<span class="tag tag--plain">Chưa thu</span>';
  if (tong > 0 && da >= tong) {
    return `<span class="tag tag--chot" title="${o.da_thu_luc ? "Ghi lúc " + esc(dhFullTime(o.da_thu_luc)) : ""}">Đã thu đủ</span>`;
  }
  return `<span class="tag tag--duyet" title="Đã thu ${esc(vnd(da))}">Thu ${esc(vnd(da))}</span>`;
}

function dhVanChuyenCell(o, st) {
  if (st.cho_doi_soat_vd) {
    const tone = st.tt_yc_vd === "manual_required" ? "huy" : "duyet";
    return `<span class="dh-stack"><span class="tag tag--${tone}">${esc(VAN_DON_YEU_CAU_LABEL[st.tt_yc_vd] || st.tt_yc_vd)}</span>`
      + `<span class="dh-sub">${esc(o.van_don_client_order_code || o.ma_don)}</span></span>`;
  }
  if (!o.ma_van_don) {
    return '<span class="dh-sub" style="margin-top:0">Chưa tạo vận đơn</span>';
  }
  const g = o.trang_thai_giao_hang || "";
  const nhan = g ? dhCapFirst(NHAN_GIAO[g] || g) : "Chưa rõ trạng thái";
  const tone = g === "delivered" ? "chot"
    : (g === "delivery_failed" || g === "cancelled") ? "huy"
      : (g === "returning" || g === "returned" || g === "ready_to_pick") ? "duyet"
        : "plain";
  const hang = o.don_vi_van_chuyen ? o.don_vi_van_chuyen.toUpperCase() + " · " : "";
  return `<span class="dh-stack"><span class="tag tag--${tone}">${esc(nhan)}</span>`
    + `<span class="dh-sub">${esc(hang + o.ma_van_don)}</span></span>`;
}

/* Hành động theo trạng thái & quyền: 1 nút chính + menu "⋯" cho thao tác phụ. */
function dhHanhDong(o) {
  const st = dhTinhTrang(o);
  const sua = dhCoSua();
  let chinh = null;
  const them = [];
  if (sua) {
    if (st.cho_duyet) {
      chinh = { attr: `data-oapprove="${o.id}"`, nhan: "Duyệt", lop: "btn--go" };
    } else if (st.cho_doi_soat_vd) {
      chinh = { attr: `data-odoisoat="${o.id}"`, nhan: "Kiểm tra GHN", lop: "btn--primary" };
    } else if (st.tao_van_don) {
      chinh = { attr: `data-ovandon="${o.id}"`, nhan: "Tạo vận đơn", lop: "btn--go" };
    } else if (st.con_mo) {
      chinh = {
        attr: `data-odathu="${o.id}" data-ma="${esc(o.ma_don)}" data-goi-y="${Number(o.tong_tien || 0) + Number(o.phi_van_chuyen || 0)}" data-da-thu="${st.da_thu}"`,
        nhan: "Xác nhận đã nhận tiền",
        lop: "btn--ghost",
      };
    }

    if (st.con_mo && !(chinh && chinh.attr.includes("data-odathu"))) {
      them.push({
        attr: `data-odathu="${o.id}" data-ma="${esc(o.ma_don)}" data-goi-y="${Number(o.tong_tien || 0) + Number(o.phi_van_chuyen || 0)}" data-da-thu="${st.da_thu}"`,
        nhan: "Xác nhận đã nhận tiền",
        goiY: "Cập nhật số tiền khách đã chuyển khoản",
      });
    }
    if (st.tao_van_don && !(chinh && chinh.attr.includes("data-ovandon"))) {
      them.push({
        attr: `data-ovandon="${o.id}"`,
        nhan: "Tạo vận đơn",
        goiY: `Đẩy vận đơn sang ${(VAN_CHUYEN?.hang || "hãng").toUpperCase()}`,
      });
    }
    if (st.cho_doi_soat_vd) {
      them.push({
        attr: `data-oxnvandon="${o.id}" data-omadon="${esc(o.ma_don)}" data-oref="${esc(o.van_don_client_order_code || o.ma_don)}"`,
        nhan: "Xác nhận GHN thủ công…",
        goiY: "Đối chiếu kết quả trên cổng GHN",
        nguy: true,
      });
    }
    if (st.erp_retry_duoc) {
      them.push({
        attr: `data-oerpretry="${o.id}"`,
        nhan: "Thử lại đồng bộ ERP",
        goiY: "Đẩy lại mã vận đơn sang Sales Order ERPNext",
      });
    }
    if (o.trang_thai !== "da_huy" && o.trang_thai !== "da_giao") {
      them.push({
        attr: `data-ocancel="${o.id}"`,
        nhan: "Huỷ đơn",
        goiY: o.ma_van_don
          ? "Chặn huỷ nếu hàng đã bàn giao hãng (BUG-17-04)"
          : "Huỷ đơn nội bộ và hoàn tồn nếu đủ điều kiện",
        nguy: true,
      });
    }
  }
  return { chinh, them };
}

function dhVeNutNhom(o, trongNgan = false) {
  const { chinh, them } = dhHanhDong(o);
  const nutChinh = chinh
    ? `<button type="button" class="btn btn--sm ${chinh.lop}" ${chinh.attr}>${esc(chinh.nhan)}</button>`
    : (!trongNgan ? `<button type="button" class="btn btn--sm btn--ghost" data-omo="${o.id}">Chi tiết</button>` : "");
  const nutThem = them.length ? `<details class="hd-them${trongNgan ? " cvx-them" : ""}">
      <summary class="btn btn--sm btn--ghost" aria-label="Thao tác khác" title="Thao tác khác">⋯</summary>
      <div class="hd-them__menu" role="menu">${them.map((m) =>
    `<button type="button" class="hd-them__muc${m.nguy ? " cvx-them__nguy" : ""}" role="menuitem" ${m.attr}>
          <span class="hd-them__ten">${esc(m.nhan)}</span><span class="hd-them__goiy">${esc(m.goiY)}</span></button>`).join("")}
      </div>
    </details>` : "";
  return `<span class="dh-act-grp">${nutChinh}${nutThem}</span>`;
}

function dhVeKpi(kpi) {
  const el = $("#orderKpi");
  if (!el || !kpi) return;
  const cur = dhState.status;
  el.innerHTML = [
    ["all", "Tổng đơn", kpi.tong_don, "trong phạm vi kênh"],
    ["cho_duyet", "Chờ duyệt", kpi.cho_duyet, "cần nhân viên xác nhận"],
    ["da_chot", "Đã chốt", kpi.da_chot, "đã xác nhận đơn hàng"],
    ["can_xu_ly", "Cần xử lý", kpi.can_xu_ly, "xin huỷ, đối soát, lỗi giao/ERP"],
  ].map(([key, label, count, hint]) => `<button type="button" class="readout__cell${cur === key ? " is-on" : ""}" data-okpi="${key}" aria-pressed="${cur === key}">
    <span class="readout__label">${label}</span><span class="readout__value">${num(count)}</span>
    <span class="readout__unit">${hint}</span></button>`).join("");
}

function dhCapNhatChip(dem) {
  if (!dem) return;
  $$("#orderfilter [data-ocnt]").forEach((b) => {
    const k = b.dataset.ocnt;
    b.textContent = dem[k] != null ? `(${dem[k]})` : "";
  });
  $$("#orderfilter .chip").forEach((c) => {
    c.classList.toggle("is-on", c.dataset.ostatus === dhState.status);
  });
}

function dhCoLoc() {
  return dhState.status !== "all" || !!dhState.q || dhState.channel !== "all"
    || dhState.thanh_toan !== "all" || dhState.van_chuyen !== "all"
    || !!dhState.tu_ngay || !!dhState.den_ngay;
}

function dhVeBang(items) {
  const box = $("#orders");
  if (!box) return;
  if (!items.length) {
    box.innerHTML = `<p class="empty">${dhCoLoc()
      ? "Không có đơn hàng nào khớp bộ lọc hiện tại."
      : "Chưa có đơn hàng nào."}</p>`;
    return;
  }

  const rowsHtml = items.map((o) => {
    const st = dhTinhTrang(o);
    const cls = (dhState.openId === o.id ? " is-on" : "")
      + (st.canh_bao_do ? " is-alert" : st.canh_bao_vang ? " is-warn" : "");
    const coTag = [
      st.xin_huy ? '<span class="tag tag--halt">Xin huỷ</span>' : "",
      st.doi_tra ? `<span class="tag tag--duyet">Đổi/trả</span>` : "",
      o.erp_van_chuyen_trang_thai === "dead" ? '<span class="tag tag--huy">Lỗi ERP</span>' : "",
    ].filter(Boolean).join(" ");
    return `<tr class="dh-tr${cls}" data-orow="${o.id}">
      <td>
        <button type="button" class="dh-code" data-omo="${o.id}">${esc(o.ma_don)}</button>
        ${o.erp_ma_don ? `<span class="dh-sub">ERP: ${esc(o.erp_ma_don)}</span>` : ""}
      </td>
      <td class="dh-col-cust">
        <span class="dh-cust">${esc(o.khach_ten)}</span>
        <span class="dh-sub">${esc(o.khach_sdt || "—")}</span>
      </td>
      <td>${srcBadge(o.channel, o.nen_tang, o.acc_channel, o.cv_channel)}</td>
      <td>
        <span class="dh-stack">
          <span class="tag tag--${ORDER_TONE[o.trang_thai] || "plain"}">${esc(ORDER_LABEL[o.trang_thai] || o.trang_thai)}</span>
          ${coTag ? `<span>${coTag}</span>` : ""}
        </span>
      </td>
      <td>${dhThanhToanBadge(o)}</td>
      <td class="dh-col-ship">${dhVanChuyenCell(o, st)}</td>
      <td class="is-num"><b>${vnd(o.tong_tien)}</b></td>
      <td class="dh-col-time" title="${esc(dhFullTime(o.created_at))}">${clock(o.created_at)}</td>
      <td class="is-act">${dhVeNutNhom(o, false)}</td>
    </tr>`;
  }).join("");

  const cardsHtml = items.map((o) => {
    const st = dhTinhTrang(o);
    const cls = (dhState.openId === o.id ? " is-on" : "")
      + (st.canh_bao_do ? " is-alert" : st.canh_bao_vang ? " is-warn" : "");
    return `<article class="dh-card${cls}" data-orow="${o.id}">
      <div class="dh-card__top">
        <button type="button" class="dh-code" data-omo="${o.id}">${esc(o.ma_don)}</button>
        <span class="tag tag--${ORDER_TONE[o.trang_thai] || "plain"}">${esc(ORDER_LABEL[o.trang_thai] || o.trang_thai)}</span>
      </div>
      <div class="dh-card__mid">
        <span><b>${esc(o.khach_ten)}</b> · ${esc(o.khach_sdt || "—")}</span>
        ${srcBadge(o.channel, o.nen_tang, o.acc_channel, o.cv_channel)}
      </div>
      <div class="dh-card__mid">
        <span>${dhThanhToanBadge(o)}</span>
        <span>${dhVanChuyenCell(o, st)}</span>
      </div>
      <div class="dh-card__bot">
        <span><b>${vnd(o.tong_tien)}</b> · <span style="color:hsl(var(--muted-foreground))">${clock(o.created_at)}</span></span>
        ${dhVeNutNhom(o, false)}
      </div>
    </article>`;
  }).join("");

  box.innerHTML = `<div class="dh-table-wrap">
      <table class="dh-table">
        <thead>
          <tr>
            <th>Mã đơn</th>
            <th>Khách hàng</th>
            <th>Kênh</th>
            <th>Trạng thái</th>
            <th>Thanh toán</th>
            <th>Vận chuyển</th>
            <th class="is-num">Tổng tiền</th>
            <th>Thời gian</th>
            <th class="is-act">Thao tác</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    <div class="dh-cards">${cardsHtml}</div>`;
}

function dhVePhanTrang(total, page, totalPages, pageSize) {
  const el = $("#orderPager");
  if (!el) return;
  if (total <= 0) { el.hidden = true; el.innerHTML = ""; return; }
  el.hidden = false;
  const tu = (page - 1) * pageSize + 1;
  const den = Math.min(total, page * pageSize);
  el.innerHTML = `<span>Hiển thị <b>${tu}–${den}</b> / <b>${total}</b> đơn hàng</span>
    <span class="dh-pager__nav">
      <button type="button" class="btn btn--sm btn--ghost" data-opage="${page - 1}"${page <= 1 ? " disabled" : ""}>← Trước</button>
      <span>Trang ${page}/${totalPages}</span>
      <button type="button" class="btn btn--sm btn--ghost" data-opage="${page + 1}"${page >= totalPages ? " disabled" : ""}>Sau →</button>
    </span>`;
}


/* ---------------- thực thi hành động đơn hàng ---------------- */

async function dhXuLyNut(btn) {
  const menu = btn.closest("details");
  if (menu) menu.open = false;

  if (btn.dataset.oapprove) {
    btn.disabled = true;
    try {
      const r = await api("/orders/" + btn.dataset.oapprove + "/approve", { method: "POST" });
      if (r.erp === "tu_choi") toast("ERP từ chối đơn " + r.ma_don + " — đơn đã huỷ, hàng trả về kho. " + (r.erp_loi || ""), true);
      else if (r.erp === "cho_lai") toast("Đã duyệt " + r.ma_don + ", nhưng chưa vào được ERP — máy tự thử lại.", true);
      else toast(r.erp_ma_don ? "Đã duyệt " + r.ma_don + " · ERP " + r.erp_ma_don + "." : "Đã duyệt đơn " + r.ma_don + ".");
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; await loadOrders(); }
    return;
  }

  if (btn.dataset.ocancel) {
    btn.disabled = true;
    try {
      const r = await api("/orders/" + btn.dataset.ocancel + "/cancel", { method: "POST" });
      const nhac = [r.can_huy_tay, r.can_hoan_tien].filter(Boolean).join(" ");
      if (nhac) toast("Đã huỷ " + r.ma_don + ". " + nhac, true);
      else toast("Đã huỷ đơn.");
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; await loadOrders(); }
    return;
  }

  if (btn.dataset.odathu) {
    const daCo = Number(btn.dataset.daThu || 0);
    const d = await hoiHop({
      tieu_de: `Xác nhận đã nhận tiền · ${btn.dataset.ma}`,
      phu: "Đối chiếu sao kê ngân hàng trước khi ghi — hệ thống không đọc được tài khoản. "
        + "Vận đơn tạo sau đó chỉ thu hộ phần còn lại.",
      truong: [
        {
          name: "so_tien", label: "Tổng số tiền đã nhận (đồng)", type: "number",
          value: daCo > 0 ? daCo : btn.dataset.goiY, min: 1, step: 1, required: true
        },
        { name: "ghi_chu", label: "Ghi chú", hint: "mã giao dịch ngân hàng…", maxlength: 300 },
      ],
      nut: "Xác nhận đã nhận tiền",
    });
    if (!d) return;
    try {
      const r = await api("/orders/" + btn.dataset.odathu + "/da-thu-tien", {
        method: "POST",
        body: JSON.stringify({ so_tien: parseInt(d.so_tien, 10), ghi_chu: d.ghi_chu || "" }),
      });
      if (r.can_sua_cod) toast("Đã ghi " + vnd(r.so_tien_da_thu) + ". " + r.can_sua_cod, true);
      else toast("Đã ghi nhận " + vnd(r.so_tien_da_thu) + " cho đơn " + r.ma_don
        + " · còn thu hộ " + vnd(r.thu_ho_cod) + ".");
      await loadOrders();
    } catch (e) { toast(e.message, true); }
    return;
  }

  if (btn.dataset.ovandon) {
    btn.disabled = true;
    try {
      const r = await api("/orders/" + btn.dataset.ovandon + "/van-don", { method: "POST", body: "{}" });
      toast(r.da_co_san ? "Đơn đã có vận đơn " + r.ma_van_don + "."
        : "Đã tạo vận đơn " + r.ma_van_don + " và nhắn mã cho khách.");
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; await loadOrders(); }
    return;
  }

  if (btn.dataset.odoisoat) {
    btn.disabled = true;
    try {
      const r = await api("/orders/" + btn.dataset.odoisoat + "/shipping-reconcile", { method: "POST" });
      if (r.ok && r.ma_van_don) toast("Đã đối soát GHN: khôi phục vận đơn " + r.ma_van_don + ".");
      else toast(r.ly_do_chan || r.loi || "Chưa xác nhận được trên GHN; cần kiểm tra thủ công.", true);
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; await loadOrders(); }
    return;
  }

  if (btn.dataset.oerpretry) {
    btn.disabled = true;
    try {
      const r = await api("/orders/" + btn.dataset.oerpretry + "/shipping-erp-retry", { method: "POST" });
      toast(r.ok ? `Đồng bộ ERP: ${ERP_SHIP_LABEL[r.trang_thai] || r.trang_thai}.`
        : (r.loi || "Đồng bộ ERP chưa thành công — máy sẽ thử lại."), !r.ok);
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; await loadOrders(); }
    return;
  }

  if (btn.dataset.oxnvandon) {
    const d = await hoiHop({
      tieu_de: `Xác nhận GHN thủ công · ${btn.dataset.omadon}`,
      phu: `Mã tham chiếu client_order_code: ${btn.dataset.oref}. Kiểm tra cổng GHN trước khi xác nhận.`,
      truong: [
        {
          name: "ket_qua",
          label: "Kết quả kiểm tra trên cổng GHN",
          type: "select",
          value: "da_co_van_don",
          options: [
            { value: "da_co_van_don", label: "GHN đã tạo vận đơn (nhập mã vận đơn bên dưới)" },
            { value: "chua_tao_tren_ghn", label: "GHN chưa tạo đơn — mở khoá tạo lại với cùng mã tham chiếu" },
          ],
          required: true,
        },
        { name: "ma_van_don", label: "Mã vận đơn GHN (bắt buộc nếu GHN đã tạo)", placeholder: "Ví dụ: L8XYZ9", maxlength: 64 },
        { name: "ghi_chu", label: "Bằng chứng / ghi chú đối soát", type: "textarea", rows: 2, required: true, maxlength: 500, placeholder: "Ví dụ: Đã kiểm tra cổng GHN ShopId..., không có đơn / đã có mã..." },
      ],
      nut: "Xác nhận",
      nguy_hiem: true,
    });
    if (!d) return;
    if (d.ket_qua === "da_co_van_don" && !d.ma_van_don) {
      toast("Vui lòng nhập mã vận đơn GHN khi chọn GHN đã tạo.", true);
      return;
    }
    try {
      const r = await api("/orders/" + btn.dataset.oxnvandon + "/shipping-manual-confirm", {
        method: "POST",
        body: JSON.stringify({
          ket_qua: d.ket_qua,
          ma_van_don: d.ma_van_don || "",
          ghi_chu: d.ghi_chu || "",
        }),
      });
      toast(r.ma_van_don
        ? `Đã xác nhận vận đơn ${r.ma_van_don}.`
        : "Đã xác nhận GHN chưa tạo đơn — có thể tạo vận đơn lại.");
      await loadOrders();
    } catch (e) { toast(e.message, true); }
  }
}

/* ---------------- gắn sự kiện một lần ---------------- */

function dhCapNhatChieuCaoToolbar() {
  const tb = $("#orderToolbar");
  const khung = $(".dh-khung");
  if (tb && khung) {
    khung.style.setProperty("--dh-toolbar-h", tb.offsetHeight + "px");
  }
}

function dhGanSuKien() {
  const view = $('.view[data-view="donhang"]');
  if (!view || view.dataset.dhBound) return;
  view.dataset.dhBound = "1";

  const tb = $("#orderToolbar", view);
  if (tb && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => dhCapNhatChieuCaoToolbar()).observe(tb);
  }
  dhCapNhatChieuCaoToolbar();

  $$("#orderfilter .chip", view).forEach((chip) =>
    chip.addEventListener("click", () => {
      dhState.status = chip.dataset.ostatus;
      state.orderFilter = dhState.status;
      dhState.page = 1;
      loadOrders();
    })
  );

  $("#orderSearch", view)?.addEventListener("input", (e) => {
    dhState.q = e.target.value.trim();
    dhState.page = 1;
    clearTimeout(dhState.searchTimer);
    dhState.searchTimer = setTimeout(() => loadOrders(), 240);
  });

  const bindSel = (sel, key) => $(sel, view)?.addEventListener("change", (e) => {
    dhState[key] = e.target.value;
    dhState.page = 1;
    loadOrders();
  });
  bindSel("#orderChannel", "channel");
  bindSel("#orderPay", "thanh_toan");
  bindSel("#orderShip", "van_chuyen");
  bindSel("#orderFrom", "tu_ngay");
  bindSel("#orderTo", "den_ngay");

  $("#orderReset", view)?.addEventListener("click", () => {
    dhState.status = "all";
    state.orderFilter = "all";
    dhState.q = "";
    dhState.channel = "all";
    dhState.thanh_toan = "all";
    dhState.van_chuyen = "all";
    dhState.tu_ngay = "";
    dhState.den_ngay = "";
    dhState.page = 1;
    if ($("#orderSearch", view)) $("#orderSearch", view).value = "";
    if ($("#orderChannel", view)) $("#orderChannel", view).value = "all";
    if ($("#orderPay", view)) $("#orderPay", view).value = "all";
    if ($("#orderShip", view)) $("#orderShip", view).value = "all";
    if ($("#orderFrom", view)) $("#orderFrom", view).value = "";
    if ($("#orderTo", view)) $("#orderTo", view).value = "";
    loadOrders();
  });

  view.addEventListener("click", async (e) => {
    if (e.target.closest("[data-oretry]")) { await loadOrders(); return; }
    const kpi = e.target.closest("[data-okpi]");
    if (kpi) {
      dhState.status = kpi.dataset.okpi;
      state.orderFilter = dhState.status;
      dhState.page = 1;
      loadOrders();
      return;
    }
    const pg = e.target.closest("[data-opage]");
    if (pg && !pg.disabled) {
      dhState.page = Math.max(1, parseInt(pg.dataset.opage, 10) || 1);
      loadOrders();
      return;
    }
    if (e.target.closest("[data-odong]")) { dhDongNgan(); return; }
    const tabBtn = e.target.closest("[data-otab]");
    if (tabBtn) {
      dhState.tab = tabBtn.dataset.otab;
      dhVeChiTiet();
      if (typeof _dongBoUrl === "function") _dongBoUrl("replace");
      $(`#orderDetail [data-otab="${dhState.tab}"]`)?.focus({ preventScroll: true });
      return;
    }
    const goTab = e.target.closest("[data-omo-tab]");
    if (goTab) {
      dhState.tab = goTab.dataset.omoTab;
      dhVeChiTiet();
      if (typeof _dongBoUrl === "function") _dongBoUrl("replace");
      $(`#orderDetail [data-otab="${dhState.tab}"]`)?.focus({ preventScroll: true });
      return;
    }
    const donTaoViec = e.target.closest("[data-don-tao-viec]");
    if (donTaoViec && typeof cvxTaoViec === "function") {
      const ct = dhState.detail;
      if (ct && String(ct.id) === String(donTaoViec.dataset.donTaoViec)) {
        cvxTaoViec({
          nhom_viec: "don_hang",
          order_id: ct.id,
          ma_don: ct.ma_don,
          order_trang_thai: ct.trang_thai,
          conversation_id: ct.conversation_id,
          contact_id: ct.contact_id,
          ten_khach: ct.khach_ten,
        });
      }
      return;
    }
    const moHt = e.target.closest("[data-omo-ht]");
    if (moHt) {
      const cid = moHt.dataset.omoHt;
      dhDongNgan({ lichSu: "none" });
      state.openConv = cid;
      state.mobileViewingChat = true;
      if (typeof doiMan === "function") doiMan("hoithoai");
      else $('[data-view="hoithoai"]')?.click();
      if (typeof loadThread === "function") loadThread(cid);
      return;
    }
    const act = e.target.closest("[data-oapprove],[data-ocancel],[data-odathu],[data-ovandon],[data-odoisoat],[data-oxnvandon],[data-oerpretry]");
    if (act) {
      e.stopPropagation();
      await dhXuLyNut(act);
      return;
    }
    if (e.target.closest("details.hd-them")) {
      e.stopPropagation();
      return;
    }
    const mo = e.target.closest("[data-omo]") || e.target.closest("[data-orow]");
    if (mo) {
      const id = mo.dataset.omo || mo.dataset.orow;
      if (id) await dhTaiChiTiet(id, true);
    }
  });

  document.addEventListener("keydown", (e) => {
    const kpi = e.target.closest?.("[data-okpi]");
    if (kpi && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); kpi.click(); return; }
    if (e.key === "Tab" && dhState.openId && dhNganHep() && !hoiDangMo) {
      const focusable = $$("#orderDetail button:not([disabled]), #orderDetail a[href], #orderDetail summary")
        .filter(el => el.getClientRects().length);
      const first = focusable[0], last = focusable.at(-1);
      if (first && (e.shiftKey ? document.activeElement === first : document.activeElement === last)) {
        e.preventDefault(); (e.shiftKey ? last : first).focus();
      }
    }
    if (e.key !== "Escape" || !dhState.openId || hoiDangMo) return;
    if (typeof chuong !== "undefined" && chuong.mo) return;
    if (state.view !== "donhang") return;
    dhDongNgan();
  });

  window.matchMedia("(max-width: 1180px)").addEventListener?.("change", () => {
    if (dhState.openId) dhMoNgan();
  });
  document.addEventListener("click", (e) => {
    const nav = e.target.closest("button[data-view]");
    if (nav && nav.dataset.view !== "donhang" && dhState.openId) dhDongNgan({ lichSu: "none" });
  });
}

async function loadOrders() {
  dhGanSuKien();
  const request = ++dhState.listRequest;
  $("#orders")?.setAttribute("aria-busy", "true");
  try {
    if (VAN_CHUYEN === null) {
      try { VAN_CHUYEN = await api("/van-chuyen/cau-hinh"); }
      catch { VAN_CHUYEN = { that: false }; }
    }
    const p = new URLSearchParams({
      status: dhState.status || "all",
      q: dhState.q || "",
      channel: dhState.channel || "all",
      thanh_toan: dhState.thanh_toan || "all",
      van_chuyen: dhState.van_chuyen || "all",
      tu_ngay: dhState.tu_ngay || "",
      den_ngay: dhState.den_ngay || "",
      page: String(dhState.page || 1),
      page_size: String(dhState.pageSize || 20),
    });
    const data = await api("/orders/bang?" + p.toString());
    if (request !== dhState.listRequest) return;
    dhState.items = data.items || [];
    dhState.page = data.page || 1;
    $("#c-donhang").textContent = (data.kpi && data.kpi.cho_duyet) || "";

    const resetBtn = $("#orderReset");
    if (resetBtn) resetBtn.hidden = !dhCoLoc();
    const sum = $("#orderSummary");
    if (sum) sum.textContent = data.total ? `${data.total} đơn khớp bộ lọc` : "";

    dhVeKpi(data.kpi);
    const channels = $("#orderChannel");
    for (const channel of data.kenh_co || []) {
      if (channels && ![...channels.options].some(option => option.value === channel)) {
        const nhan = typeof tenKenhTiepNhan === "function"
          ? tenKenhTiepNhan(channel)
          : (CHANNEL_LABEL[channel] || NEN_TANG_LABEL[channel] || channel);
        channels.add(new Option(nhan, channel));
      }
    }
    dhCapNhatChip(data.dem_trang_thai);
    dhVeBang(dhState.items);
    dhVePhanTrang(data.total || 0, dhState.page, data.total_pages || 1, data.page_size || dhState.pageSize);
    dhCapNhatChieuCaoToolbar();

    /* Nếu đang mở ngăn chi tiết (đã có dữ liệu) và người dùng không mở menu ⋯, cập nhật êm dữ liệu chi tiết. */
    if (dhState.openId && dhState.detail && !$("#orderDetail details[open]")) {
      await dhTaiChiTiet(dhState.openId, false, { lichSu: "none" });
    }
  } catch (e) {
    if (request !== dhState.listRequest) return;
    $("#orders").innerHTML = `<p class="empty" role="alert">Không tải được đơn hàng: ${esc(e.message)} <button type="button" class="btn btn--sm" data-oretry>Thử lại</button></p>`;
    $("#orderPager").hidden = true;
    $("#orderSummary").textContent = "Không tải được dữ liệu";
  } finally {
    if (request === dhState.listRequest) $("#orders")?.setAttribute("aria-busy", "false");
  }
}

/* ---------------- kho hàng (2 tab: Tồn kho + Sổ biến động kho) ---------------- */

// Nhãn biến động và loại nhập kho dùng chung cho Đơn hàng và module Kho (05b-kho.js).
// hàng đã xuất / hoàn về chỉ nhập lại sau kiểm tra qua Nhập hàng hoàn.
const KHO_LY_DO = {
  ban: "xuất bán",
  huy_don: "huỷ đơn (tự hoàn)",
  hoan_hang: "nhập hàng hoàn",
  erp_tu_choi: "ERP từ chối",
  nhap: "nhập kho",
  kiem_ke: "kiểm kê",
};

const KHO_NHAP_LOAI = [
  { value: "nhap", label: "Nhập kho thông thường" },
  { value: "hoan_hang", label: "Nhập hàng hoàn từ đơn" },
];
/* ---------------- side panel chi tiết đơn hàng (3 tab) ---------------- */

function dhMoNgan() {
  const panel = $("#orderDetail");
  const layout = $("#orderLayout");
  if (!panel || !layout) return;
  if (panel.hidden) dhState.quayVe = document.activeElement;
  panel.hidden = false;
  panel.setAttribute("role", dhNganHep() ? "dialog" : "complementary");
  panel.setAttribute("aria-modal", String(dhNganHep()));
  layout.classList.add("is-ngan");
  document.body.classList.toggle("dh-khoa-cuon", dhNganHep());
}

function dhDongNgan(tuyChon = {}) {
  dhState.detailRequest++;
  const daMo = Boolean(dhState.openId);
  const panel = $("#orderDetail");
  const layout = $("#orderLayout");
  dhState.openId = null;
  dhState.detail = null;
  if (panel) { panel.hidden = true; panel.innerHTML = ""; }
  layout?.classList.remove("is-ngan");
  document.body.classList.remove("dh-khoa-cuon");
  $$("#orders [data-orow]").forEach((r) => r.classList.remove("is-on"));
  const ve = dhState.quayVe;
  dhState.quayVe = null;
  if (ve && document.contains(ve)) ve.focus({ preventScroll: true });
  if (daMo && (!tuyChon || tuyChon.lichSu !== "none") && typeof _dongNganHoacQuayLai === "function") {
    _dongNganHoacQuayLai("#/donhang");
  }
}

/* Vùng cảnh báo chung gọn ở đầu panel (chỉ 1 dòng/vấn đề + nút nhảy tab). */
function dhVeCanhBaoChung(o, st, curTab) {
  const items = [];
  if (st.xin_huy) items.push({ halt: true, text: `Khách xin huỷ (${dhFullTime(o.yeu_cau_huy_luc)})`, tab: "tong_quan" });
  if (st.doi_tra) items.push({ halt: false, text: "Khách yêu cầu đổi/trả hàng", tab: "tong_quan" });
  if (st.cho_dong_bo) items.push({ halt: false, text: "Đơn chưa vào kho/ERP", tab: "tong_quan" });
  if (st.cho_doi_soat_vd) {
    items.push({
      halt: st.tt_yc_vd === "manual_required",
      text: VAN_DON_YEU_CAU_LABEL[st.tt_yc_vd] || st.tt_yc_vd,
      tab: "van_chuyen",
    });
  }
  if (o.trang_thai_giao_hang === "delivery_failed") items.push({ halt: true, text: "Giao hàng thất bại — hàng đang ở hãng", tab: "van_chuyen" });
  else if (o.trang_thai_giao_hang === "returning") items.push({ halt: false, text: "Đơn đang hoàn về kho", tab: "van_chuyen" });
  else if (o.trang_thai_giao_hang === "returned") items.push({ halt: false, text: "Đã hoàn về — cần kiểm tra nhập kho", tab: "van_chuyen" });
  if (o.erp_van_chuyen_trang_thai === "dead") items.push({ halt: true, text: "Lỗi đồng bộ vận đơn sang ERPNext", tab: "erp" });
  if (!items.length) return "";
  const anyHalt = items.some((x) => x.halt);
  return `<div class="dh-alert-bar${anyHalt ? " is-halt" : ""}">${items.map((x) =>
    `<div class="dh-alert-bar__item${x.halt ? " dh-alert-bar__item--halt" : ""}">`
    + `<span><b>${esc(x.text)}</b></span>`
    + (curTab !== x.tab
      ? `<button type="button" class="dh-alert-bar__go" data-omo-tab="${x.tab}">Xem xử lý →</button>`
      : "")
    + `</div>`
  ).join("")}</div>`;
}

/* Chi tiết cảnh báo riêng từng tab để tránh lặp lại ở cả 3 tab. */
function dhVeCanhBaoTab(o, st, tab) {
  const list = [];
  if (tab === "tong_quan") {
    if (st.xin_huy) {
      list.push(`<div class="dh-alert dh-alert--halt"><b>Khách xin huỷ — ${esc(dhFullTime(o.yeu_cau_huy_luc))}</b>`
        + `${o.yeu_cau_huy_ly_do ? esc(o.yeu_cau_huy_ly_do) + "<br>" : ""}`
        + `Dừng đóng gói và gọi lại cho khách trước khi quyết định.</div>`);
    }
    if (st.doi_tra) {
      const loai = ({ doi: "đổi hàng", tra: "trả hàng" })[o.yeu_cau_doi_tra_loai] || "đổi/trả";
      list.push(`<div class="dh-alert"><b>Khách xin ${loai} — ${esc(dhFullTime(o.yeu_cau_doi_tra_luc))}</b>`
        + `${o.yeu_cau_doi_tra_ly_do ? esc(o.yeu_cau_doi_tra_ly_do) + "<br>" : ""}`
        + `Liên hệ khách kiểm tra tình trạng sản phẩm trước khi nhập hàng hoàn tại Kho → Nhập.</div>`);
    }
    if (st.cho_dong_bo) {
      list.push(`<div class="dh-alert"><b>Chưa vào được kho/ERP</b>`
        + `${o.erp_loi ? esc(o.erp_loi) : "Đang chờ đẩy Sales Order sang ERPNext."}`
        + `${o.erp_so_lan_thu ? ` (đã thử ${o.erp_so_lan_thu} lần)` : ""}`
        + `<br>Khách đã được hứa sẽ có người gọi xác nhận; máy đang tự thử lại.</div>`);
    }
  } else if (tab === "van_chuyen") {
    if (st.cho_doi_soat_vd) {
      list.push(`<div class="dh-alert${st.tt_yc_vd === "manual_required" ? " dh-alert--halt" : ""}">`
        + `<b>${esc(VAN_DON_YEU_CAU_LABEL[st.tt_yc_vd] || st.tt_yc_vd)}</b>`
        + `Mã tham chiếu <b>${esc(o.van_don_client_order_code || o.ma_don)}</b>`
        + `${o.van_don_so_lan_doi_soat ? ` · đã đối soát ${o.van_don_so_lan_doi_soat} lần` : ""}.<br>`
        + `${esc(o.van_don_ly_do_chan || o.van_don_loi_cuoi || "Đã tạm khoá tạo lại để tránh tạo trùng vận đơn GHN.")}</div>`);
    }
    if (o.trang_thai_giao_hang === "delivery_failed") {
      list.push(`<div class="dh-alert dh-alert--halt"><b>Giao hàng thất bại</b>`
        + `Hàng vẫn đang ở phía hãng vận chuyển — hệ thống chặn huỷ/tự cộng kho. Gọi khách hẹn giao lại hoặc làm việc với hãng hoàn hàng.</div>`);
    } else if (o.trang_thai_giao_hang === "returning") {
      list.push(`<div class="dh-alert"><b>Hàng đang hoàn về kho</b>`
        + `Hàng chưa quay về kệ — hệ thống chặn huỷ/hoàn kho cho tới khi hãng xác nhận đã trả hàng về shop.</div>`);
    } else if (o.trang_thai_giao_hang === "returned") {
      list.push(`<div class="dh-alert"><b>Hãng đã hoàn hàng về kho</b>`
        + `Hệ thống KHÔNG tự động cộng tồn kho. Kiểm tra số lượng &amp; nguyên seal rồi nhập lại qua <b>Kho → Nhập (Nhập hàng hoàn)</b>.</div>`);
    }
  } else if (tab === "erp") {
    if (o.erp_van_chuyen_trang_thai === "dead") {
      list.push(`<div class="dh-alert dh-alert--halt"><b>Lỗi đồng bộ vận đơn sang ERPNext</b>`
        + `${esc(o.erp_van_chuyen_loi || "Đồng bộ thất bại sau nhiều lần thử.")} Kiểm tra Sales Order và bấm <b>Thử lại đồng bộ vận đơn ERP</b> bên dưới.</div>`);
    }
  }
  return list.join("");
}

function dhVeTabTongQuan(ct) {
  const items = Array.isArray(ct.items) ? ct.items : [];
  const daThu = Number(ct.so_tien_da_thu || 0);
  const phiShip = Number(ct.phi_van_chuyen || 0);
  const tong = Number(ct.tong_tien || 0);
  const cod = Math.max(0, tong - daThu);
  const itemsHtml = items.length
    ? `<table class="dh-items-tbl">
        <thead><tr><th>Sản phẩm</th><th>SL</th><th>Thành tiền</th></tr></thead>
        <tbody>${items.map((it) => `<tr>
          <td>${esc(it.ten || it.ma || "Sản phẩm")}${it.ma ? `<span class="dh-sub">${esc(it.ma)} · ${vnd(it.don_gia)}</span>` : ""}</td>
          <td>&times;${Number(it.so_luong || 1)}</td>
          <td>${vnd(it.thanh_tien)}</td>
        </tr>`).join("")}</tbody>
      </table>`
    : '<p class="cvx-muc__trong">Không có danh sách sản phẩm.</p>';

  const convBtn = ct.conversation_id && coQuyen("hoi_thoai.doc")
    ? `<button type="button" class="cvx-lk" data-omo-ht="${esc(ct.conversation_id)}">
         <span class="cvx-lk__loai">Hội thoại gốc</span>
         <span class="cvx-lk__ten">Mở cuộc trò chuyện →</span>
       </button>`
    : "";
  const cvList = Array.isArray(ct.cong_viec) ? ct.cong_viec : [];
  const taoViecBtn = coQuyen("cong_viec.sua")
    ? `<button type="button" class="btn btn--sm btn--ghost" data-don-tao-viec="${esc(ct.id)}">+ Tạo việc</button>`
    : "";
  const cvHtml = (cvList.length || taoViecBtn)
    ? `<section class="cvx-muc">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px">
          <h4 class="cvx-muc__tieu" style="margin:0">Công việc liên quan (${cvList.length})</h4>
          ${taoViecBtn}
        </div>
        ${cvList.length ? `<ul class="dh-timeline">${cvList.map((v) => `<li>
          <b>${esc(v.tieu_de)}</b> · <span class="tag tag--plain">${esc(({moi: "Chờ xử lý", dang_lam: "Đang làm", xong: "Hoàn thành", huy: "Đã hủy"})[v.trang_thai] || "Chưa rõ")}</span>
          ${v.ket_qua ? `<div style="margin-top:2px">${esc(v.ket_qua)}</div>` : ""}
          <time>${esc(dhFullTime(v.tao_luc))}</time>
        </li>`).join("")}</ul>` : '<p class="cvx-muc__trong">Chưa có công việc nào gắn đơn này.</p>'}
      </section>`
    : "";

  return `<section class="cvx-muc">
      <h4 class="cvx-muc__tieu">Khách hàng &amp; giao nhận</h4>
      <dl class="cvx-tq">
        <div><dt>Khách hàng</dt><dd>${esc(ct.khach_ten || "—")}</dd></div>
        <div><dt>Số điện thoại</dt><dd>${esc(ct.khach_sdt || "—")}</dd></div>
        <div style="grid-column:1 / -1"><dt>Địa chỉ giao hàng</dt><dd>${esc(ct.khach_dia_chi || "—")}</dd></div>
        ${ct.ghi_chu ? `<div style="grid-column:1 / -1"><dt>Ghi chú</dt><dd>${esc(ct.ghi_chu)}</dd></div>` : ""}
      </dl>
      ${convBtn ? `<div class="cvx-lk-ds" style="margin-top:10px">${convBtn}</div>` : ""}
    </section>
    <section class="cvx-muc">
      <h4 class="cvx-muc__tieu">Sản phẩm &amp; thanh toán</h4>
      ${itemsHtml}
      <div class="dh-sum-list">
        <div class="dh-sum-row"><span>Tiền hàng</span><span>${vnd(tong)}</span></div>
        ${phiShip > 0 ? `<div class="dh-sum-row"><span>Phí vận chuyển</span><span>${vnd(phiShip)}</span></div>` : ""}
        <div class="dh-sum-row"><span>Đã thanh toán trước</span><span>${vnd(daThu)}</span></div>
        <div class="dh-sum-row dh-sum-cod"><span>Còn thu hộ (COD)</span><span>${vnd(cod)}</span></div>
      </div>
    </section>
    ${cvHtml}`;
}

function dhVeTabVanChuyen(ct, st) {
  const g = ct.trang_thai_giao_hang || "";
  const layHang = ct.van_don_da_lay_hang === true
    ? "Đã bàn giao hãng"
    : ct.van_don_da_lay_hang === false
    ? "Chưa lấy hàng (tại kho)"
    : (ct.ma_van_don ? "Chưa rõ (đơn cũ — chặn hoàn tự động)" : "—");
  const rec = ct.reconciliation || {};
  const ls = Array.isArray(ct.lich_su_giao_hang) ? [...ct.lich_su_giao_hang].reverse() : [];
  const bd = Array.isArray(ct.bien_dong_kho) ? ct.bien_dong_kho : [];
  const lyDoMap = {
    ban: "Xuất bán", huy_don: "Huỷ đơn", hoan_hang: "Nhập hàng hoàn",
    erp_tu_choi: "ERP từ chối", nhap: "Nhập kho", kiem_ke: "Kiểm kê",
  };
  return `<section class="cvx-muc">
      <h4 class="cvx-muc__tieu">Thông tin vận đơn</h4>
      <dl class="cvx-tq">
        <div><dt>Hãng vận chuyển</dt><dd>${ct.don_vi_van_chuyen ? esc(ct.don_vi_van_chuyen.toUpperCase()) : "Chưa gán"}</dd></div>
        <div><dt>Mã vận đơn</dt><dd>${ct.ma_van_don ? `<b>${esc(ct.ma_van_don)}</b>` : "Chưa tạo"}</dd></div>
        <div><dt>Trạng thái giao</dt><dd>${g ? esc(dhCapFirst(NHAN_GIAO[g] || g)) : "Chưa có"}</dd></div>
        <div><dt>Phí vận chuyển</dt><dd>${Number(ct.phi_van_chuyen || 0) > 0 ? vnd(ct.phi_van_chuyen) : "—"}</dd></div>
        <div><dt>Bằng chứng lấy hàng</dt><dd>${esc(layHang)}</dd></div>
        <div><dt>Cập nhật cuối</dt><dd>${esc(dhFullTime(ct.cap_nhat_van_chuyen_luc))}</dd></div>
      </dl>
    </section>
    <section class="cvx-muc">
      <h4 class="cvx-muc__tieu">Đối soát tạo vận đơn</h4>
      <dl class="cvx-tq">
        <div><dt>Trạng thái yêu cầu</dt><dd>${esc(VAN_DON_YEU_CAU_LABEL[rec.trang_thai] || rec.trang_thai || "Chưa gửi hãng")}</dd></div>
        <div><dt>Mã tham chiếu</dt><dd>${esc(rec.client_order_code || ct.ma_don)}</dd></div>
        <div><dt>Số lần đối soát</dt><dd>${Number(rec.so_lan_doi_soat || 0)}</dd></div>
        <div><dt>Xác nhận bởi</dt><dd>${esc(rec.xac_nhan_boi || "—")}</dd></div>
        ${rec.ly_do_chan || rec.loi_cuoi ? `<div style="grid-column:1 / -1"><dt>Chi tiết</dt><dd>${esc(rec.ly_do_chan || rec.loi_cuoi)}</dd></div>` : ""}
      </dl>
      ${st.cho_doi_soat_vd && dhCoSua() ? `<div class="cvx-muc__nut">
        <button type="button" class="btn btn--sm btn--primary" data-odoisoat="${ct.id}">Kiểm tra GHN</button>
        <button type="button" class="btn btn--sm btn--halt" data-oxnvandon="${ct.id}" data-omadon="${esc(ct.ma_don)}" data-oref="${esc(rec.client_order_code || ct.ma_don)}">Xác nhận GHN</button>
      </div>` : ""}
    </section>
    <section class="cvx-muc">
      <h4 class="cvx-muc__tieu">Tiến trình giao hàng (${ls.length})</h4>
      ${ls.length ? `<ul class="dh-timeline">${ls.map((e) => `<li>
        <b>${esc(dhCapFirst(NHAN_GIAO[e.status] || e.status || "Cập nhật"))}</b>
        ${e.carrier ? ` · ${esc(String(e.carrier).toUpperCase())}` : ""}
        ${e.description ? `<div>${esc(e.description)}</div>` : ""}
        <time>${esc(dhFullTime(e.time))}</time>
      </li>`).join("")}</ul>` : '<p class="cvx-muc__trong">Chưa có cập nhật hành trình từ hãng vận chuyển.</p>'}
    </section>
    <section class="cvx-muc">
      <h4 class="cvx-muc__tieu">Biến động kho của đơn (${bd.length})</h4>
      ${bd.length ? `<ul class="dh-timeline">${bd.map((b) => `<li>
        <b>${esc(b.ma)}</b> · ${b.thay_doi > 0 ? "+" : ""}${b.thay_doi} (${esc(lyDoMap[b.ly_do] || b.ly_do)})
        ${b.ghi_chu ? `<div>${esc(b.ghi_chu)}</div>` : ""}
        <time>#${b.id} · ${esc(dhFullTime(b.luc))}</time>
      </li>`).join("")}</ul>` : '<p class="cvx-muc__trong">Chưa ghi nhận biến động kho cho đơn này.</p>'}
    </section>`;
}

function dhVeTabErp(ct, st) {
  const ttShip = ct.erp_van_chuyen_trang_thai || "not_required";
  const erpOrderState = ct.erp_ma_don
    ? "Đã tạo Sales Order"
    : ct.trang_thai === "cho_dong_bo"
    ? "Đang chờ đồng bộ đơn"
    : "Chưa đẩy sang ERPNext";
  return `<section class="cvx-muc">
      <h4 class="cvx-muc__tieu">Liên kết đơn hàng ERPNext</h4>
      <dl class="cvx-tq">
        <div><dt>Mã Sales Order</dt><dd>${ct.erp_ma_don ? `<b>${esc(ct.erp_ma_don)}</b>` : "Chưa liên kết"}</dd></div>
        <div><dt>Trạng thái đơn ERP</dt><dd>${esc(erpOrderState)}</dd></div>
        <div><dt>Số lần thử đơn</dt><dd>${Number(ct.erp_so_lan_thu || 0)}</dd></div>
        <div><dt>Lỗi tạo đơn ERP</dt><dd>${esc(ct.erp_loi || "Không có")}</dd></div>
      </dl>
    </section>
    <section class="cvx-muc">
      <h4 class="cvx-muc__tieu">Đồng bộ vận đơn sang ERPNext</h4>
      <dl class="cvx-tq">
        <div><dt>Trạng thái đồng bộ</dt><dd><span class="tag tag--${ERP_SHIP_TONE[ttShip] || "plain"}">${esc(ERP_SHIP_LABEL[ttShip] || ttShip)}</span></dd></div>
        <div><dt>Số lần thử</dt><dd>${Number(ct.erp_van_chuyen_so_lan_thu || 0)}</dd></div>
        <div><dt>Đồng bộ gần nhất</dt><dd>${esc(dhFullTime(ct.erp_van_chuyen_dong_bo_luc))}</dd></div>
        <div><dt>Lịch thử lại</dt><dd>${esc(dhFullTime(ct.erp_van_chuyen_thu_lai_luc))}</dd></div>
        ${ct.erp_van_chuyen_loi ? `<div style="grid-column:1 / -1"><dt>Chi tiết / Lỗi</dt><dd>${esc(ct.erp_van_chuyen_loi)}</dd></div>` : ""}
      </dl>
      ${ttShip === "skipped_cancelled"
        ? '<p class="cvx-muc__trong" style="margin-top:8px">Sales Order trên ERPNext đã bị huỷ nên hệ thống tự động bỏ qua đồng bộ vận đơn (không sinh lỗi lặp).</p>'
        : ""}
      ${st.erp_retry_duoc && dhCoSua() ? `<div class="cvx-muc__nut">
        <button type="button" class="btn btn--sm btn--primary" data-oerpretry="${ct.id}">Thử lại đồng bộ vận đơn ERP</button>
      </div>` : ""}
    </section>`;
}

function dhVeChiTiet() {
  const panel = $("#orderDetail");
  const ct = dhState.detail;
  if (!panel || !ct) return;
  const st = dhTinhTrang(ct);
  const tab = dhState.tab || "tong_quan";
  const bodyHtml = tab === "van_chuyen"
    ? dhVeTabVanChuyen(ct, st)
    : tab === "erp"
    ? dhVeTabErp(ct, st)
    : dhVeTabTongQuan(ct);

  panel.innerHTML = `<header class="cvx-ngan__dau">
      <div class="cvx-ngan__hang">
        <span class="tag tag--${ORDER_TONE[ct.trang_thai] || "plain"}">${esc(ORDER_LABEL[ct.trang_thai] || ct.trang_thai)}</span>
        ${srcBadge(ct.channel, ct.nen_tang, ct.acc_channel, ct.cv_channel)}
        <button type="button" class="btn btn--sm btn--ghost cvx-ngan__dong" data-odong aria-label="Đóng chi tiết">✕</button>
      </div>
      <h3 class="cvx-ngan__ten" id="orderDetailTitle" tabindex="-1">${esc(ct.ma_don)}</h3>
      <div class="dh-head-meta">
        <span>${esc(dhFullTime(ct.created_at))}</span>
        <span class="dh-head-total">${vnd(ct.tong_tien)}</span>
      </div>
      <div class="cvx-ngan__hang cvx-ngan__hd">${dhVeNutNhom(ct, true)}</div>
    </header>
    <div class="dh-tabs" role="tablist" aria-label="Chi tiết đơn hàng">
      <button type="button" role="tab" class="dh-tab${tab === "tong_quan" ? " is-on" : ""}" data-otab="tong_quan" aria-selected="${tab === "tong_quan"}">Tổng quan</button>
      <button type="button" role="tab" class="dh-tab${tab === "van_chuyen" ? " is-on" : ""}" data-otab="van_chuyen" aria-selected="${tab === "van_chuyen"}">Vận chuyển</button>
      <button type="button" role="tab" class="dh-tab${tab === "erp" ? " is-on" : ""}" data-otab="erp" aria-selected="${tab === "erp"}">Đồng bộ ERP</button>
    </div>
    ${dhVeCanhBaoChung(ct, st, tab)}
    <div class="cvx-ngan__than">
      ${dhVeCanhBaoTab(ct, st, tab)}
      ${bodyHtml}
    </div>`;
}

async function dhTaiChiTiet(id, cuon = true, tuyChon = {}) {
  if (!id) return;
  const request = ++dhState.detailRequest;
  const doiDon = dhState.openId !== id;
  if (cuon) {
    dhState.openId = id;
    if (doiDon) {
      dhState.detail = null;
      if (!tuyChon || tuyChon.lichSu !== "none") dhState.tab = "tong_quan";
      $("#orderDetail").innerHTML = '<button type="button" class="btn btn--sm" data-odong>Đóng chi tiết</button><p class="empty" role="status">Đang tải chi tiết…</p>';
    }
    dhMoNgan();
    if ((!tuyChon || tuyChon.lichSu !== "none") && typeof _dongBoUrl === "function") _dongBoUrl("push");
  }
  try {
    const d = await api(`/orders/${encodeURIComponent(id)}`);
    if (request !== dhState.detailRequest || state.view !== "donhang") return;
    dhState.openId = id;
    dhState.detail = d;
    dhMoNgan();
    dhVeChiTiet();
    $$("#orders [data-orow]").forEach((r) => r.classList.toggle("is-on", r.dataset.orow === id));
    if (cuon) $("#orderDetailTitle")?.focus({ preventScroll: true });
  } catch (e) {
    if (request !== dhState.detailRequest) return;
    if (dhState.openId === id || cuon) {
      dhDongNgan({ lichSu: "none" });
      if (typeof _dongBoUrl === "function") _dongBoUrl("replace");
    }
    toast(e.message, true);
  }
}
/* ---------------- Kho hàng & Sổ biến động (tách từ 05-don-kho.js) ---------------- */

const khoState = {
  tab: "ton_kho",
  status: "all",
  q: "",
  category: "all",
  page: 1,
  pageSize: 20,
  sanPham: [],
  meta: null,
  listRequest: 0,
  bdQ: "",
  bdLyDo: "all",
  bdChieu: "all",
  bdTu: "",
  bdDen: "",
  bdPage: 1,
  bdPageSize: 20,
  bdRequest: 0,
  bdTimer: null,
};

function khoCoLoc() {
  return Boolean(
    (khoState.status && khoState.status !== "all")
    || khoState.q
    || (khoState.category && khoState.category !== "all")
  );
}

function khoBdCoLoc() {
  return Boolean(
    khoState.bdQ
    || (khoState.bdLyDo && khoState.bdLyDo !== "all")
    || (khoState.bdChieu && khoState.bdChieu !== "all")
    || khoState.bdTu
    || khoState.bdDen
  );
}

function khoCapNhatChieuCaoToolbar() {
  for (const [tbSel, panelSel] of [
    ["#khoToolbar", "#khoTabTon"],
    ["#khoBdToolbar", "#khoTabBienDong"],
  ]) {
    const tb = $(tbSel);
    const panel = $(panelSel);
    if (tb && panel && !panel.hidden) {
      panel.style.setProperty("--dh-toolbar-h", tb.offsetHeight + "px");
    }
  }
}

function khoChuyenTab(tab, tuyChon = {}) {
  khoState.tab = tab === "bien_dong" ? "bien_dong" : "ton_kho";
  const view = $('.view[data-view="kho"]');
  $$("[data-ktab]", view).forEach((b) => {
    const on = b.dataset.ktab === khoState.tab;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
  const ton = $("#khoTabTon", view);
  const bd = $("#khoTabBienDong", view);
  if (ton) ton.hidden = khoState.tab !== "ton_kho";
  if (bd) bd.hidden = khoState.tab !== "bien_dong";
  khoCapNhatChieuCaoToolbar();
  if ((!tuyChon || tuyChon.lichSu !== "none") && typeof _dongBoUrl === "function") {
    _dongBoUrl("push");
  }
  if (!tuyChon || !tuyChon.khongTai) loadKho();
}

function khoVeKpi(k) {
  const giaNote = k.so_ma_chua_biet_gia
    ? `theo giá bán · ${k.so_ma_chua_biet_gia} mã chưa có giá`
    : "tính theo giá bán hiện tại";
  const muc = [
    { id: "all", nhan: "Mã hàng", val: num(k.tong_ma), sub: "đang theo dõi trong kho" },
    { id: "het", nhan: "Hết hàng", val: num(k.het_hang), sub: "tồn khả dụng = 0" },
    { id: "sap_het", nhan: "Sắp hết", val: num(k.sap_het), sub: `từ 1 đến ≤ ${k.nguong_sap_het}` },
  ];
  const cards = muc.map((m) => `
    <button type="button" class="readout__cell${khoState.status === m.id ? " is-on" : ""}" data-kkpi="${m.id}" aria-pressed="${khoState.status === m.id}">
      <span class="readout__label">${esc(m.nhan)}</span>
      <span class="readout__value">${m.val}</span>
      <span class="readout__unit">${esc(m.sub)}</span>
    </button>`).join("");
  const valCard = `
    <div class="readout__cell readout__cell--tinh">
      <span class="readout__label">Giá trị tồn (giá bán)</span>
      <span class="readout__value">${vnd(k.gia_tri_ton)}</span>
      <span class="readout__unit">${esc(giaNote)}</span>
    </div>`;
  $("#khoCards").innerHTML = cards + valCard;
}

function khoCapNhatChip(k) {
  const counts = {
    all: k.tong_ma || 0,
    sap_het: k.sap_het || 0,
    het: k.het_hang || 0,
  };
  $$("#khofilter .chip").forEach((c) => {
    c.classList.toggle("is-on", c.dataset.kstatus === (khoState.status || "all"));
  });
  $$("#khofilter [data-kcnt]").forEach((el) => {
    const n = counts[el.dataset.kcnt];
    el.textContent = n != null ? `(${n})` : "";
  });
  const sel = $("#khoStatus");
  if (sel && [...sel.options].some((o) => o.value === khoState.status)) {
    sel.value = khoState.status;
  }
}

function khoLocSanPham(ds) {
  const q = (khoState.q || "").trim().toLowerCase();
  const cat = khoState.category || "all";
  const st = khoState.status || "all";
  return ds.filter((x) => {
    if (st === "het" && x.so_luong !== 0) return false;
    if (st === "sap_het" && !(x.so_luong > 0 && x.so_luong <= (khoState.meta?.nguong_sap_het ?? 10))) return false;
    if (st === "con_hang" && x.so_luong === 0) return false;
    if (cat !== "all" && (x.loai || "") !== cat) return false;
    if (q) {
      const hit = String(x.ma || "").toLowerCase().includes(q)
        || String(x.ten || "").toLowerCase().includes(q);
      if (!hit) return false;
    }
    return true;
  });
}

function khoTrangThai(x) {
  if (x.so_luong === 0) return { label: "Hết hàng", tag: "tag--huy", row: "is-alert" };
  if (x.sap_het) return { label: "Sắp hết", tag: "tag--duyet", row: "is-warn" };
  return { label: "Còn hàng", tag: "tag--auto", row: "" };
}

function khoAnh(x) {
  /* Ảnh sản phẩm trên bảng và thẻ kho. `loading="lazy"` tránh mở hàng trăm kết nối cùng lúc. */
  return x.co_anh
    ? `<img class="kho__anh" src="/api/san-pham/${encodeURIComponent(x.ma)}/anh" alt="" loading="lazy" data-xemanh="${esc(x.ma)}">`
    : '<span class="kho__anh kho__anh--trong">—</span>';
}

function khoVePhanTrang(boxId, pageAttr, total, page, totalPages, pageSize, unitLabel) {
  const el = $(boxId);
  if (!el) return;
  if (!total || (totalPages <= 1 && total <= pageSize)) {
    el.hidden = true;
    el.innerHTML = "";
    return;
  }
  const tu = (page - 1) * pageSize + 1;
  const den = Math.min(total, page * pageSize);
  el.hidden = false;
  el.innerHTML = `
    <span>Hiển thị <b>${tu}–${den}</b> / ${total} ${unitLabel}</span>
    <span class="dh-pager__nav">
      <button type="button" class="btn btn--sm btn--ghost" ${pageAttr}="${page - 1}" ${page <= 1 ? "disabled" : ""}>← Trước</button>
      <span>Trang ${page}/${totalPages}</span>
      <button type="button" class="btn btn--sm btn--ghost" ${pageAttr}="${page + 1}" ${page >= totalPages ? "disabled" : ""}>Sau →</button>
    </span>`;
}

function khoVeTon() {
  const dsLoc = khoLocSanPham(khoState.sanPham);
  const total = dsLoc.length;
  const ps = khoState.pageSize || 20;
  const totalPages = Math.max(1, Math.ceil(total / ps));
  khoState.page = Math.min(Math.max(1, khoState.page || 1), totalPages);
  const start = (khoState.page - 1) * ps;
  const pageItems = dsLoc.slice(start, start + ps);
  const coSua = typeof coQuyen !== "function" || coQuyen("kho.sua");

  const resetBtn = $("#khoReset");
  if (resetBtn) resetBtn.hidden = !khoCoLoc();

  if (!pageItems.length) {
    $("#khoRows").innerHTML = '<p class="empty">Không có sản phẩm nào khớp bộ lọc.</p>';
    khoVePhanTrang("#khoPager", "data-kpage", 0, 1, 1, ps, "mã hàng");
    return;
  }

  const rowsHtml = pageItems.map((x) => {
    const st = khoTrangThai(x);
    const them = [x.dung_tich, ...(x.da_phu_hop || []).slice(0, 2)].filter(Boolean).join(" · ");
    const nuts = coSua ? `
      <span class="dh-act-grp">
        <button type="button" class="btn btn--sm" data-knhap="${esc(x.ma)}" data-kten="${esc(x.ten)}" data-kton="${x.so_luong}">Nhập</button>
        <button type="button" class="btn btn--sm" data-kkiemke="${esc(x.ma)}" data-kten="${esc(x.ten)}" data-kton="${x.so_luong}">Kiểm kê</button>
      </span>` : '<span class="kho-sku">Chỉ xem</span>';
    return `
      <tr class="dh-tr ${st.row}">
        <td>
          <div class="kho-sp">
            ${khoAnh(x)}
            <div class="kho-sp__info">
              <div class="kho-ten">${esc(x.ten)}</div>
              <div class="kho-sku mono">SKU: ${esc(x.ma)}</div>
              ${them ? `<div class="kho-meta">${esc(them)}</div>` : ""}
            </div>
          </div>
        </td>
        <td>${esc(x.loai || "—")}</td>
        <td class="is-num mono">${x.gia != null ? vnd(x.gia) : '<span class="kho-sku">Chưa rõ giá</span>'}</td>
        <td class="is-num mono"><b>${num(x.so_luong)}</b></td>
        <td><span class="tag ${st.tag}">${st.label}</span></td>
        <td class="is-act kho-act-col">${nuts}</td>
      </tr>`;
  }).join("");

  const cardsHtml = pageItems.map((x) => {
    const st = khoTrangThai(x);
    const nuts = coSua ? `
      <button type="button" class="btn btn--sm" data-knhap="${esc(x.ma)}" data-kten="${esc(x.ten)}" data-kton="${x.so_luong}">Nhập</button>
      <button type="button" class="btn btn--sm" data-kkiemke="${esc(x.ma)}" data-kten="${esc(x.ten)}" data-kton="${x.so_luong}">Kiểm kê</button>` : "";
    return `
      <article class="dh-card ${st.row}">
        <div class="dh-card__top">
          <div class="kho-card__sp">
            ${khoAnh(x)}
            <div class="kho-sp__info">
              <div class="kho-ten">${esc(x.ten)}</div>
              <div class="kho-sku mono">SKU: ${esc(x.ma)}</div>
            </div>
          </div>
          <span class="tag ${st.tag}">${st.label}</span>
        </div>
        <div class="dh-card__mid">
          <span class="kho-card__meta">${esc(x.loai || "Chưa phân loại")} · ${x.gia != null ? vnd(x.gia) : "Chưa rõ giá"}</span>
          <span class="mono">Tồn: <b>${num(x.so_luong)}</b></span>
        </div>
        ${nuts ? `<div class="dh-card__bot kho-card__bot">${nuts}</div>` : ""}
      </article>`;
  }).join("");

  $("#khoRows").innerHTML = `
    <div class="dh-table-wrap">
      <table class="dh-table kho-table">
        <thead>
          <tr>
            <th>Sản phẩm</th>
            <th>Danh mục</th>
            <th class="is-num">Giá bán</th>
            <th class="is-num">Tồn khả dụng</th>
            <th>Trạng thái</th>
            <th class="is-act kho-act-col">Thao tác</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    <div class="dh-cards">${cardsHtml}</div>`;

  khoVePhanTrang("#khoPager", "data-kpage", total, khoState.page, totalPages, ps, "mã hàng");
  khoGanNutDong();
}

function khoVeHopNhap(form, ctx, ma, ten, tonHienTai) {
  const info = document.createElement("div");
  info.className = "kho-modal-info";
  info.innerHTML = `
    <div class="kho-modal-info__sp"><b>${esc(ten || ma)}</b><span class="kho-sku mono">SKU: ${esc(ma)}</span></div>
    <div class="kho-modal-info__cell"><span>Tồn hiện tại</span><b class="mono">${num(tonHienTai)}</b></div>
    <div class="kho-modal-info__cell"><span>Tồn dự kiến</span><b class="mono" data-kdu-kien>${num(tonHienTai)}</b></div>`;
  const hoanBox = document.createElement("div");
  hoanBox.className = "kho-hoan-box";
  hoanBox.hidden = true;
  ctx.khoi.innerHTML = "";
  ctx.khoi.append(info, hoanBox);
  ctx.khoi.hidden = false;

  const loaiEl = form.elements.loai;
  const maDonEl = form.elements.ma_don;
  const slEl = form.elements.so_luong;
  const maDonField = maDonEl?.closest(".field");
  let timer = null;
  let reqId = 0;
  let hoanState = null;

  const capNhat = () => {
    const isHoan = loaiEl.value === "hoan_hang";
    if (maDonField) maDonField.hidden = !isHoan;
    if (maDonEl) maDonEl.required = isHoan;
    hoanBox.hidden = !isHoan;
    const q = parseInt(slEl.value, 10);
    const dkEl = info.querySelector("[data-kdu-kien]");
    if (dkEl) dkEl.textContent = num(tonHienTai + (Number.isFinite(q) && q > 0 ? q : 0));

    let loi = "";
    if (isHoan) {
      const md = (maDonEl.value || "").trim();
      if (!md) {
        hoanBox.classList.remove("is-err");
        hoanBox.innerHTML = '<span class="kho-sku">Nhập mã đơn hàng để kiểm tra điều kiện và số lượng còn được hoàn.</span>';
      } else if (hoanState && hoanState.loading) {
        hoanBox.classList.remove("is-err");
        hoanBox.innerHTML = `<span class="kho-sku">Đang kiểm tra đơn ${esc(md)}…</span>`;
      } else if (hoanState && hoanState.ma_don === md) {
        const vuot = Number.isFinite(q) && hoanState.du_dieu_kien && q > hoanState.con_lai;
        if (!hoanState.du_dieu_kien) loi = hoanState.thong_bao || "Đơn chưa đủ điều kiện nhập hoàn.";
        else if (vuot) loi = `Số lượng nhập (${q}) vượt quá số còn được nhập (${hoanState.con_lai}).`;
        hoanBox.classList.toggle("is-err", Boolean(loi));
        hoanBox.innerHTML = `
          <div>Mã đơn: <b class="mono">${esc(md)}</b></div>
          <div class="kho-hoan-box__grid">
            <div><span>Đã bán</span><b class="mono">${num(hoanState.da_ban)}</b></div>
            <div><span>Đã hoàn</span><b class="mono">${num(hoanState.da_hoan)}</b></div>
            <div><span>Còn được nhập</span><b class="mono">${num(hoanState.con_lai)}</b></div>
          </div>
          ${loi ? `<div class="kho-hoan-box__loi">${esc(loi)}</div>` : ""}`;
      }
    }
    ctx.loiEl.textContent = loi;
    ctx.nutGui.disabled = Boolean(isHoan && hoanState && hoanState.ma_don === (maDonEl.value || "").trim() && loi);
  };

  const traDonHoan = () => {
    const md = (maDonEl.value || "").trim();
    if (loaiEl.value !== "hoan_hang" || !md) { hoanState = null; capNhat(); return; }
    const myReq = ++reqId;
    hoanState = { loading: true, ma_don: md };
    capNhat();
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const res = await api(`/kho/${encodeURIComponent(ma)}/hoan-hang-info?ma_don=${encodeURIComponent(md)}`);
        if (myReq !== reqId) return;
        hoanState = { ...res, ma_don: md, loading: false };
      } catch (err) {
        if (myReq !== reqId) return;
        hoanState = { ma_don: md, du_dieu_kien: false, da_ban: 0, da_hoan: 0, con_lai: 0, thong_bao: err.message, loading: false };
      }
      capNhat();
    }, 200);
  };

  loaiEl.addEventListener("change", traDonHoan);
  maDonEl.addEventListener("input", traDonHoan);
  slEl.addEventListener("input", capNhat);
  capNhat();
  return () => clearTimeout(timer);
}

function khoVeHopKiemKe(form, ctx, ma, ten, tonHeThong) {
  const info = document.createElement("div");
  info.className = "kho-modal-info kho-modal-info--3";
  info.innerHTML = `
    <div class="kho-modal-info__sp"><b>${esc(ten || ma)}</b><span class="kho-sku mono">SKU: ${esc(ma)}</span></div>
    <div class="kho-modal-info__cell"><span>Tồn hệ thống</span><b class="mono">${num(tonHeThong)}</b></div>
    <div class="kho-modal-info__cell"><span>Thực tế</span><b class="mono" data-kthuc-te>${num(tonHeThong)}</b></div>
    <div class="kho-modal-info__cell"><span>Chênh lệch</span><b class="mono" data-klech>0 (khớp)</b></div>`;
  ctx.khoi.innerHTML = "";
  ctx.khoi.append(info);
  ctx.khoi.hidden = false;

  const slEl = form.elements.so_luong_moi;
  const capNhat = () => {
    const val = slEl.value === "" ? NaN : parseInt(slEl.value, 10);
    const ttEl = info.querySelector("[data-kthuc-te]");
    const lechEl = info.querySelector("[data-klech]");
    if (!Number.isFinite(val)) {
      ttEl.textContent = "—";
      lechEl.textContent = "—";
      lechEl.className = "mono";
      return;
    }
    const lech = val - tonHeThong;
    ttEl.textContent = num(val);
    lechEl.textContent = lech > 0 ? `+${num(lech)}` : lech < 0 ? num(lech) : "0 (khớp)";
    lechEl.className = `mono ${lech > 0 ? "kho-delta--in" : lech < 0 ? "kho-delta--out" : ""}`;
  };
  slEl.addEventListener("input", capNhat);
  capNhat();
}

function khoGanNutDong() {
  $$("[data-knhap]").forEach((b) => b.addEventListener("click", async () => {
    if (typeof coQuyen === "function" && !coQuyen("kho.sua")) { toast("Không có quyền nhập kho.", true); return; }
    const ma = b.dataset.knhap, ten = b.dataset.kten || ma, ton = parseInt(b.dataset.kton || "0", 10) || 0;
    const d = await hoiHop({
      tieu_de: `Nhập kho · ${ma}`,
      phu: "Chọn nhập thông thường hoặc nhập hàng hoàn từ đơn đã hoàn về kho.",
      modal_kho: true,
      truong: [
        { name: "loai", label: "Loại nhập kho", type: "select", value: "nhap", options: KHO_NHAP_LOAI },
        { name: "ma_don", label: "Mã đơn hàng", hint: "bắt buộc khi nhập hàng hoàn", placeholder: "VD: AS261126...", maxlength: 64, hidden: true },
        { name: "so_luong", label: "Số lượng nhập", type: "number", value: "", placeholder: "Nhập số lượng thực tế…", min: 1, max: 100000, step: 1, required: true },
        { name: "ghi_chu", label: "Ghi chú", hint: "số lô, tình trạng hàng hoàn…", maxlength: 300 },
      ],
      nut: "Xác nhận nhập kho",
      onRender: (form, ctx) => khoVeHopNhap(form, ctx, ma, ten, ton),
    });
    if (!d) return;
    if (d.loai === "hoan_hang" && !d.ma_don) { toast("Nhập hàng hoàn bắt buộc phải nhập mã đơn hàng.", true); return; }
    const khoa = (typeof crypto !== "undefined" && crypto.randomUUID) ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    try {
      const r = await api(`/kho/${encodeURIComponent(ma)}/nhap`, {
        method: "POST",
        body: JSON.stringify({
          loai: d.loai || "nhap", ma_don: d.loai === "hoan_hang" ? d.ma_don : null,
          so_luong: parseInt(d.so_luong, 10), ghi_chu: d.ghi_chu || "", khoa_chong_trung: khoa,
        }),
      });
      toast(r.ly_do === "hoan_hang"
        ? `${r.ma}: nhập hàng hoàn đơn ${r.ma_don} (${r.da_hoan}/${r.da_ban}) · tồn mới ${r.ton_moi}`
        : `${r.ma}: tồn mới ${r.ton_moi}`);
      loadKho();
    } catch (e) { toast(e.message, true); }
  }));

  // Kiểm kê bắt buộc có lý do và tính chênh lệch ngay khi nhập.
  $$("[data-kkiemke]").forEach((b) => b.addEventListener("click", async () => {
    if (typeof coQuyen === "function" && !coQuyen("kho.sua")) { toast("Không có quyền kiểm kê kho.", true); return; }
    const ma = b.dataset.kkiemke, ten = b.dataset.kten || ma, ton = parseInt(b.dataset.kton || "0", 10) || 0;
    const d = await hoiHop({
      tieu_de: `Kiểm kê · ${ma}`,
      phu: "Nhập số đếm thực tế và lý do chênh lệch (bắt buộc để truy vết sổ kho).",
      modal_kho: true,
      truong: [
        { name: "so_luong_moi", label: "Số lượng thực tế", type: "number", value: ton, min: 0, max: 100000, step: 1, required: true },
        { name: "ly_do", label: "Lý do kiểm kê", placeholder: "Vỡ, mất, đếm sai…", required: true, minlength: 3, maxlength: 300 },
      ],
      nut: "Ghi kiểm kê",
      onRender: (form, ctx) => khoVeHopKiemKe(form, ctx, ma, ten, ton),
    });
    if (!d) return;
    try {
      const r = await api(`/kho/${encodeURIComponent(ma)}/kiem-ke`, {
        method: "POST",
        body: JSON.stringify({ so_luong_moi: parseInt(d.so_luong_moi, 10), ly_do: d.ly_do }),
      });
      toast(`${r.ma}: ${r.cu} → ${r.moi} (lệch ${r.lech > 0 ? "+" : ""}${r.lech})`);
      loadKho();
    } catch (e) { toast(e.message, true); }
  }));
}

function khoVeBienDong(data) {
  const items = data.items || [];
  const ps = data.page_size || khoState.bdPageSize || 20;
  const resetBtn = $("#khoBdReset");
  if (resetBtn) resetBtn.hidden = !khoBdCoLoc();

  if (!items.length) {
    $("#khoSo").innerHTML = '<p class="empty">Không có biến động kho nào khớp bộ lọc.</p>';
    khoVePhanTrang("#khoBdPager", "data-kbdpage", 0, 1, 1, ps, "biến động");
    return;
  }

  const coGhiChu = items.some((b) => Boolean(b.ghi_chu));
  const rowsHtml = items.map((b) => {
    const tang = b.thay_doi > 0;
    const giam = b.thay_doi < 0;
    const tdCls = tang ? "kho-delta--in" : giam ? "kho-delta--out" : "";
    const tdTxt = tang ? `+${num(b.thay_doi)}` : num(b.thay_doi);
    const lyDo = dhCapFirst(KHO_LY_DO[b.ly_do] || b.ly_do);
    const lyDoTag = giam ? "tag--huy" : b.ly_do === "hoan_hang" || b.ly_do === "nhap" ? "tag--auto" : "tag--plain";
    const donHtml = b.ma_don ? `<button type="button" class="dh-code mono" data-kbd-don="${esc(b.ma_don)}">${esc(b.ma_don)}</button>` : "—";
    const thieuCanCu = b.do_tin_cay_ton === "thieu_can_cu";
    const tonSauHtml = b.ton_sau != null
      ? `${num(b.ton_sau)}${thieuCanCu ? `<div class="kho-sku" title="${esc(b.ly_do_tin_cay)}">Thiếu mốc đầu kỳ</div>` : ""}`
      : "—";
    const duyetHtml = b.nguoi_phe_duyet && b.nguoi_phe_duyet !== b.nguoi_thuc_hien
      ? `<div class="kho-sku">Duyệt: ${esc(b.nguoi_phe_duyet)}</div>` : "";
    return `
      <tr class="dh-tr">
        <td class="dh-col-time" title="${esc(dhFullTime(b.luc))}">${esc(clock(b.luc))} · ${esc(hhmm(b.luc))}</td>
        <td>
          <div class="kho-sp__info">
            <div class="kho-ten">${esc(b.ten || b.ma)}</div>
            <div class="kho-sku mono">${esc(b.ma)}</div>
          </div>
        </td>
        <td><span class="tag ${lyDoTag}">${esc(lyDo)}</span></td>
        <td class="is-num mono ${tdCls}">${tdTxt}</td>
        <td class="is-num mono" title="${thieuCanCu ? esc(b.ly_do_tin_cay) : ""}">${tonSauHtml}</td>
        <td>${donHtml}</td>
        <td>${esc(b.nguoi_thuc_hien || "—")}${duyetHtml}</td>
        ${coGhiChu ? `<td class="kho-note">${esc(b.ghi_chu || "—")}</td>` : ""}
      </tr>`;
  }).join("");

  const cardsHtml = items.map((b) => {
    const tang = b.thay_doi > 0;
    const giam = b.thay_doi < 0;
    const tdCls = tang ? "kho-delta--in" : giam ? "kho-delta--out" : "";
    const tdTxt = tang ? `+${num(b.thay_doi)}` : num(b.thay_doi);
    const lyDo = dhCapFirst(KHO_LY_DO[b.ly_do] || b.ly_do);
    const thieuCanCu = b.do_tin_cay_ton === "thieu_can_cu";
    return `
      <article class="dh-card ${giam ? "is-alert" : ""}">
        <div class="dh-card__top">
          <div class="kho-sp__info">
            <div class="kho-ten">${esc(b.ten || b.ma)}</div>
            <div class="kho-sku mono">${esc(b.ma)} · ${esc(dhFullTime(b.luc))}</div>
          </div>
          <span class="mono ${tdCls}">${tdTxt}</span>
        </div>
        <div class="dh-card__mid">
          <span class="tag ${giam ? "tag--huy" : "tag--auto"}">${esc(lyDo)}</span>
          <span class="mono" title="${thieuCanCu ? esc(b.ly_do_tin_cay) : ""}">Tồn sau: <b>${b.ton_sau != null ? num(b.ton_sau) : "—"}</b>${thieuCanCu ? " <small>(thiếu mốc đầu kỳ)</small>" : ""}</span>
        </div>
        <div class="dh-card__bot kho-card__meta">
          <span>${b.ma_don ? `Đơn: <b class="mono">${esc(b.ma_don)}</b>` : "Không gắn đơn"}</span>
          <span>${esc(b.nguoi_thuc_hien || "—")}${b.nguoi_phe_duyet && b.nguoi_phe_duyet !== b.nguoi_thuc_hien ? ` · Duyệt: ${esc(b.nguoi_phe_duyet)}` : ""}</span>
        </div>
        ${b.ghi_chu ? `<div class="kho-note">${esc(b.ghi_chu)}</div>` : ""}
      </article>`;
  }).join("");

  $("#khoSo").innerHTML = `
    <div class="dh-table-wrap">
      <table class="dh-table kho-bd-table">
        <thead>
          <tr>
            <th>Thời gian</th>
            <th>Sản phẩm / SKU</th>
            <th>Loại biến động</th>
            <th class="is-num">Thay đổi</th>
            <th class="is-num">Tồn sau</th>
            <th>Mã đơn</th>
            <th>Người thực hiện</th>
            ${coGhiChu ? "<th>Ghi chú</th>" : ""}
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    <div class="dh-cards">${cardsHtml}</div>`;

  khoVePhanTrang("#khoBdPager", "data-kbdpage", data.total || 0, data.page || 1, data.total_pages || 1, ps, "biến động");
}

async function loadKhoBienDong() {
  const req = ++khoState.bdRequest;
  $("#khoSo")?.setAttribute("aria-busy", "true");
  try {
    const p = new URLSearchParams({
      q: khoState.bdQ || "",
      ly_do: khoState.bdLyDo || "all",
      chieu: khoState.bdChieu || "all",
      tu_ngay: khoState.bdTu || "",
      den_ngay: khoState.bdDen || "",
      page: String(khoState.bdPage || 1),
      page_size: String(khoState.bdPageSize || 20),
    });
    const data = await api("/kho/bien-dong/bang?" + p.toString());
    if (req !== khoState.bdRequest) return;
    khoState.bdPage = data.page || 1;
    khoVeBienDong(data);
    khoCapNhatChieuCaoToolbar();
  } catch (e) {
    if (req !== khoState.bdRequest) return;
    $("#khoSo").innerHTML = `<p class="empty" role="alert">${esc(e.message)}</p>`;
    $("#khoBdPager").hidden = true;
  } finally {
    if (req === khoState.bdRequest) $("#khoSo")?.setAttribute("aria-busy", "false");
  }
}

function khoGanSuKien() {
  const view = $('.view[data-view="kho"]');
  if (!view || view.dataset.khoBound) return;
  view.dataset.khoBound = "1";

  if (!window._slaTipDocBound) {
    window._slaTipDocBound = true;
    const dongHetTip = (tru = null) => {
      $$(".sla-tip-boc.is-open").forEach((b) => {
        if (b !== tru) {
          b.classList.remove("is-open");
          b.querySelector("[data-sla-tip]")?.setAttribute("aria-expanded", "false");
        }
      });
    };
    document.addEventListener("click", (ev) => {
      const nut = ev.target.closest("[data-sla-tip]");
      if (nut) {
        ev.preventDefault();
        const boc = nut.closest(".sla-tip-boc");
        const dangMo = boc.classList.contains("is-open");
        dongHetTip(boc);
        boc.classList.toggle("is-open", !dangMo);
        nut.setAttribute("aria-expanded", dangMo ? "false" : "true");
        return;
      }
      if (!ev.target.closest(".sla-tip-boc")) dongHetTip();
    });
    document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") dongHetTip(); });
  }

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => khoCapNhatChieuCaoToolbar());
    $("#khoToolbar", view) && ro.observe($("#khoToolbar", view));
    $("#khoBdToolbar", view) && ro.observe($("#khoBdToolbar", view));
  }

  $$("[data-ktab]", view).forEach((btn) =>
    btn.addEventListener("click", () => khoChuyenTab(btn.dataset.ktab))
  );

  $$("#khofilter .chip", view).forEach((chip) =>
    chip.addEventListener("click", () => {
      khoState.status = chip.dataset.kstatus;
      state.khoFilter = khoState.status;
      khoState.page = 1;
      khoCapNhatChip(khoState.meta || {});
      khoVeTon();
    })
  );

  $("#khoSearch", view)?.addEventListener("input", (e) => {
    khoState.q = e.target.value;
    khoState.page = 1;
    khoVeTon();
  });

  $("#khoCategory", view)?.addEventListener("change", (e) => {
    khoState.category = e.target.value;
    khoState.page = 1;
    khoVeTon();
  });

  $("#khoStatus", view)?.addEventListener("change", (e) => {
    khoState.status = e.target.value;
    state.khoFilter = khoState.status;
    khoState.page = 1;
    khoCapNhatChip(khoState.meta || {});
    khoVeTon();
  });

  $("#khoReset", view)?.addEventListener("click", () => {
    khoState.status = "all";
    state.khoFilter = "all";
    khoState.q = "";
    khoState.category = "all";
    khoState.page = 1;
    if ($("#khoSearch", view)) $("#khoSearch", view).value = "";
    if ($("#khoCategory", view)) $("#khoCategory", view).value = "all";
    if ($("#khoStatus", view)) $("#khoStatus", view).value = "all";
    khoCapNhatChip(khoState.meta || {});
    khoVeTon();
  });

  $("#khoBdSearch", view)?.addEventListener("input", (e) => {
    khoState.bdQ = e.target.value.trim();
    khoState.bdPage = 1;
    clearTimeout(khoState.bdTimer);
    khoState.bdTimer = setTimeout(() => loadKhoBienDong(), 220);
  });

  const bindBd = (sel, key) => $(sel, view)?.addEventListener("change", (e) => {
    khoState[key] = e.target.value;
    khoState.bdPage = 1;
    loadKhoBienDong();
  });
  bindBd("#khoBdReason", "bdLyDo");
  bindBd("#khoBdDir", "bdChieu");
  bindBd("#khoBdFrom", "bdTu");
  bindBd("#khoBdTo", "bdDen");

  $("#khoBdReset", view)?.addEventListener("click", () => {
    khoState.bdQ = "";
    khoState.bdLyDo = "all";
    khoState.bdChieu = "all";
    khoState.bdTu = "";
    khoState.bdDen = "";
    khoState.bdPage = 1;
    if ($("#khoBdSearch", view)) $("#khoBdSearch", view).value = "";
    if ($("#khoBdReason", view)) $("#khoBdReason", view).value = "all";
    if ($("#khoBdDir", view)) $("#khoBdDir", view).value = "all";
    if ($("#khoBdFrom", view)) $("#khoBdFrom", view).value = "";
    if ($("#khoBdTo", view)) $("#khoBdTo", view).value = "";
    loadKhoBienDong();
  });

  view.addEventListener("click", (e) => {
    const kpi = e.target.closest("[data-kkpi]");
    if (kpi) {
      khoState.status = kpi.dataset.kkpi;
      state.khoFilter = khoState.status;
      khoState.page = 1;
      if (khoState.tab !== "ton_kho") khoChuyenTab("ton_kho");
      else { khoVeKpi(khoState.meta || {}); khoCapNhatChip(khoState.meta || {}); khoVeTon(); }
      return;
    }
    const kpg = e.target.closest("[data-kpage]");
    if (kpg && !kpg.disabled) {
      khoState.page = Math.max(1, parseInt(kpg.dataset.kpage, 10) || 1);
      khoVeTon();
      return;
    }
    const bpg = e.target.closest("[data-kbdpage]");
    if (bpg && !bpg.disabled) {
      khoState.bdPage = Math.max(1, parseInt(bpg.dataset.kbdpage, 10) || 1);
      loadKhoBienDong();
      return;
    }
    const donBtn = e.target.closest("[data-kbd-don]");
    if (donBtn) {
      const maDon = donBtn.dataset.kbdDon;
      dhState.q = maDon;
      dhState.status = "all";
      dhState.page = 1;
      if ($("#orderSearch")) $("#orderSearch").value = maDon;
      if (typeof doiMan === "function") doiMan("donhang");
      else $('[data-view="donhang"]')?.click();
    }
  });
}

/* ---------------- kết nối kho / ERP ---------------- */

/* Mức của bộ kiểm khác mức của bộ sức khoẻ: ở đây "chan" nghĩa là CHƯA DÙNG
   ĐƯỢC, không phải "đang hỏng". Dùng chung bảng màu nhưng đổi tên cho khớp. */
const ERP_TONE = { tot: "auto", canh_bao: "assist", chan: "halt" };
const ERP_LABEL = { tot: "Đủ", canh_bao: "Cảnh báo", chan: "CHẶN" };

/* Dòng cấu hình ERP gần như không đổi, nhưng đọc nó thì CHẠM VÀO ERP THẬT.
   `loadKho()` nằm trong vòng làm mới 6 giây, nên không có phanh thì mở tab
   Kho rồi đi ăn trưa là 600 lượt gọi ERP mỗi giờ.

   `ep = true` cho lúc người vừa bấm Thử kết nối — họ cần thấy ngay. */
const ERP_CAUHINH_MOI_MS = 60000;
let erpCauHinhLuc = 0;

async function loadErpCauHinh(ep = false) {
  const box = $("#erpcauhinh");
  if (!box) return;
  if (!ep && box.innerHTML.trim()
    && Date.now() - erpCauHinhLuc < ERP_CAUHINH_MOI_MS) return;
  erpCauHinhLuc = Date.now();
  try {
    const d = await api("/erp/suc-khoe");
    const chuaNoi = d.nguon === "tep";
    box.innerHTML = `<div class="row">
      <span class="row__flag row__flag--${chuaNoi ? "assist" : d.mach_mo ? "halt" : "auto"}"></span>
      <div class="row__main">
        <b>Nguồn: ${esc(d.nguon)}</b>
        <span class="row__sub">${chuaNoi
        ? "Đang đọc tệp data/catalog.json trên đĩa — CHƯA nối ERP thật. Đặt ERP_LOAI=erpnext hoặc odoo trong .env rồi khởi động lại."
        : (d.mach_mo
          ? "NGẮT MẠCH đang mở — giá và tồn kho đang trả “không biết”"
          : "đang trả lời bình thường")}</span>
      </div>
      <span class="tag tag--${chuaNoi ? "assist" : d.song ? "auto" : "halt"}">${chuaNoi ? "chưa nối" : d.song ? "sống" : "không gọi được"}</span>
    </div>`;
  } catch (e) {
    box.innerHTML = `<p class="empty">Không đọc được cấu hình: ${esc(e.message)}</p>`;
  }
}

$("#erpthu")?.addEventListener("click", async () => {
  const box = $("#erpketqua");
  const btn = $("#erpthu");
  btn.disabled = true;
  /* Nói rõ nó GỌI THẬT. Người bấm cần biết mình đang tiêu hạn mức API của
     cửa hàng, không phải đọc một con số đã lưu sẵn. */
  box.innerHTML = '<p class="empty">Đang gọi thật vào ERP…</p>';
  try {
    const d = await api("/erp/kiem-ket-noi", { method: "POST" });
    const dau = `<div class="row"><span class="row__flag row__flag--${ERP_TONE[d.trang_thai]}"></span>
      <div class="row__main"><b>${d.san_sang ? "SẴN SÀNG đọc" : "CHƯA DÙNG ĐƯỢC"}</b>
      <span class="row__sub">ERP_LOAI=${esc(d.erp_loai)} · đẩy đơn ${d.ghi_don ? "BẬT" : "tắt"}${d.ma_kho ? " · kho " + esc(d.ma_kho) : ""}</span></div></div>`;
    box.innerHTML = dau + d.muc.map((m) => `<div class="row">
        <span class="row__flag row__flag--${ERP_TONE[m.trang_thai] || "plain"}"></span>
        <div class="row__main"><b>${esc(m.ten)}</b>
          <span class="row__sub">${esc(m.ghi_chu)}</span>
          ${m.goi_y ? `<span class="row__sub">└─ ${esc(m.goi_y)}</span>` : ""}</div>
        <span class="row__side">
          ${m.ten === "Bảng giá"
        /* Mục DUY NHẤT máy không tự quyết được. Nút nằm ngay cạnh nó,
           không nằm trong một màn cài đặt nào khác: người vừa đọc dòng
           cảnh báo là người đang có đủ ngữ cảnh để bấm. */
        ? `<button type="button" class="btn btn--sm" data-bg-xacnhan="${m.trang_thai === "tot" ? "go" : "ghi"}">${m.trang_thai === "tot" ? "Gỡ xác nhận" : "Tôi đã kiểm"}</button>`
        : ""}
          <span class="tag tag--${ERP_TONE[m.trang_thai] || "plain"}">${ERP_LABEL[m.trang_thai] || m.trang_thai}</span>
        </span>
      </div>`).join("");
    loadErpCauHinh(true);
  } catch (e) {
    box.innerHTML = `<p class="empty">Không kiểm được: ${esc(e.message)}</p>`;
  } finally {
    btn.disabled = false;
  }
});

async function loadKho() {
  khoGanSuKien();
  loadErpCauHinh();
  const req = ++khoState.listRequest;
  const k = await api("/kho");
  if (req !== khoState.listRequest) return;
  khoState.meta = k;
  khoState.sanPham = k.san_pham || [];
  khoState.status = state.khoFilter || khoState.status || "all";
  $("#c-kho").textContent = (k.het_hang + k.sap_het) || "";

  const cats = [...new Set(khoState.sanPham.map((x) => x.loai).filter(Boolean))].sort((a, b) => a.localeCompare(b, "vi"));
  ganLuaChon($("#khoCategory"), '<option value="all">Mọi danh mục</option>' + cats.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join(""));

  khoVeKpi(k);
  khoCapNhatChip(k);
  khoVeTon();
  if (khoState.tab === "bien_dong") {
    await loadKhoBienDong();
  }
  khoCapNhatChieuCaoToolbar();
}

if (typeof document !== "undefined") khoGanSuKien();

/* ================= TẠO ĐƠN HÀNG THỦ CÔNG TỪ HỘI THOẠI (BA-DH-01.2) =================
 *
 * Ngăn kéo `.cvx-tao` gắn trên <body> (ngoài `#convdetail`) để:
 *   · vòng làm mới 6 giây của khung hội thoại KHÔNG xoá dữ liệu đang nhập;
 *   · mở/đóng Drawer KHÔNG làm mất nội dung tin nhắn đang soạn trong `#replyform`;
 *   · tái sử dụng trực tiếp bố cục Drawer, nút, thẻ, combobox và biến màu Light/Dark hiện có.
 *
 * Mọi giá bán chính thức, tồn kho, quyền hạn và nguồn đơn đều do Backend
 * (`POST /api/orders`, BA-DH-01.1) quyết định; giao diện chỉ hiển thị và gửi
 * giá/tổng tiền xác nhận để phát hiện lệch giá (`GIA_THAY_DOI`).
 */

const donTao = {
  convId: null, conv: null, items: [], danhMuc: [],
  daTaiDanhMuc: false, dangTaiDanhMuc: false, loiDanhMuc: "",
  goiY: [], chonGoiY: -1, daSua: new Set(), goc: { ten: "", sdt: "", dia_chi: "" },
  idem: { key: null, vanTay: null }, xacNhanDatThem: false,
  deXuatAiId: null, deXuatAiTieuDe: "", canhBao: null, dangGui: false, quayVe: null, moSeq: 0,
};

/* ---------------- quyền & điều kiện hiển thị ---------------- */

function _boDauTim(s) {
  return String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/gi, "d").toLowerCase().trim();
}

function htHopLeTaoDon(c) {
  if (!c || !c.id) return false;
  if ((typeof laNhom === "function" && laNhom(c)) || Number(c.thread_type) === 1) return false;
  const ch = String(c.channel || "").trim().toLowerCase();
  const nt = String(c.nen_tang || "").trim().toLowerCase();
  return !!(ch && ch !== "phong_thu" && nt !== "phong_thu" && !c.la_phong_thu && !c.is_sandbox);
}

function coQuyenTaoDonHT() {
  return !!(state.toiQuyen && state.toiQuyen.has("don.tao") && state.toiQuyen.has("hoi_thoai.doc"));
}

function coQuyenDocSanPhamHT() {
  return !!(state.toiQuyen && state.toiQuyen.has("kho.doc"));
}

function hienNutTaoDonHT(c) {
  return htHopLeTaoDon(c) && coQuyenTaoDonHT() && coQuyenDocSanPhamHT();
}

const _tienDon = (n) => (typeof vnd === "function" ? vnd(n) : `${Number(n || 0).toLocaleString("vi-VN")}đ`);
const _nhanTrangThaiDon = (tt) => (typeof ORDER_LABEL !== "undefined" && ORDER_LABEL[tt]) || tt || "—";

/* ---------------- vòng đời Drawer & cảnh báo rời đi ---------------- */

function _resetDonTao(conv = null) {
  donTao.convId = conv ? String(conv.id) : null;
  donTao.conv = conv;
  donTao.items = [];
  donTao.goiY = [];
  donTao.chonGoiY = -1;
  donTao.daSua = new Set();
  donTao.goc = { ten: conv ? (conv.customer_name || "").trim() : "", sdt: "", dia_chi: "" };
  donTao.idem = { key: null, vanTay: null };
  donTao.xacNhanDatThem = false;
  donTao.deXuatAiId = null;
  donTao.deXuatAiTieuDe = "";
  donTao.canhBao = null;
  donTao.dangGui = false;
}

function donTaoKhung() {
  let o = $("#donTao");
  if (o) return o;
  o = document.createElement("div");
  o.id = "donTao";
  o.className = "cvx-tao don-tao";
  o.hidden = true;
  o.innerHTML = `<div class="cvx-tao__nen" data-don-tao-dong="1"></div>
    <section class="cvx-tao__ngan don-tao__ngan" role="dialog" aria-modal="true" aria-labelledby="donTaoTen">
      <form class="cvx-tao__form" id="donTaoForm" novalidate></form>
    </section>`;
  document.body.append(o);
  donTaoBatSuKien(o);
  return o;
}

function donTaoDangMo() {
  const o = $("#donTao");
  return !!(o && !o.hidden && donTao.convId);
}

function donTaoCoDuLieuChuaGui() {
  if (!donTaoDangMo()) return false;
  if (donTao.items.length > 0) return true;
  const f = $("#donTaoForm");
  if (!f) return false;
  const val = (name) => (f.querySelector(`[name="${name}"]`)?.value || "").trim();
  return val("khach_ten") !== donTao.goc.ten
    || val("khach_sdt") !== donTao.goc.sdt
    || val("khach_dia_chi") !== donTao.goc.dia_chi
    || !!val("ghi_chu")
    || !!f.querySelector('[name="khach_da_xac_nhan"]')?.checked;
}

function donTaoDong(boQuaCanhBao = false) {
  const o = $("#donTao");
  if (!o || o.hidden || (!boQuaCanhBao && donTao.dangGui)) return;
  o.hidden = true;
  document.body.classList.remove("cvx-khoa-cuon");
  _resetDonTao(null);
  const f = $("#donTaoForm");
  if (f) f.innerHTML = "";
  const ve = donTao.quayVe;
  donTao.quayVe = null;
  if (ve && document.contains(ve)) ve.focus({ preventScroll: true });
}

async function donTaoYeuCauDong() {
  if (!donTaoDangMo() || donTao.dangGui) return true;
  if (!donTaoCoDuLieuChuaGui()) { donTaoDong(true); return true; }
  const ok = await hoiHop({
    tieu_de: "Đóng biểu mẫu tạo đơn?",
    phu: "Dữ liệu đơn hàng bạn đang nhập chưa được gửi sẽ bị xóa.",
    truong: [], nut: "Đóng và bỏ dữ liệu", nguy_hiem: true,
  });
  if (!ok) return false;
  donTaoDong(true);
  return true;
}

async function donTaoXacNhanChuyenHT(nextConvId) {
  if (!donTaoDangMo() || (nextConvId && String(nextConvId) === String(donTao.convId))) return true;
  return donTaoYeuCauDong();
}

function donTaoKiemTraChuyenHoiThoai(currentConvId) {
  if (donTaoDangMo() && (!currentConvId || String(currentConvId) !== String(donTao.convId))) {
    donTaoDong(true);
  }
}

/* ---------------- vẽ thành phần trong Drawer ---------------- */

function _donTaoTongHop() {
  let tongSl = 0;
  let tongTien = 0;
  for (const it of donTao.items) {
    tongSl += it.so_luong;
    tongTien += it.don_gia * it.so_luong;
  }
  return { tongSl, tongTien };
}

function _capNhatTongDon() {
  const { tongSl, tongTien } = _donTaoTongHop();
  const oSl = $("#donTaoTongSl");
  const oTien = $("#donTaoTongTien");
  if (oSl) oSl.textContent = `${tongSl} sản phẩm`;
  if (oTien) oTien.textContent = _tienDon(tongTien);
}

function _datCanhBao(cb) {
  donTao.canhBao = cb;
  const box = $("#donTaoCanhBao");
  if (!box) return;
  if (!cb) {
    box.hidden = true;
    box.className = "cvx-tao__canh don-tao__canh";
    box.innerHTML = "";
    return;
  }
  box.hidden = false;
  box.className = `cvx-tao__canh don-tao__canh${cb.nguyHiem ? " don-tao__canh--loi" : ""}`;
  box.innerHTML = `<div class="don-tao__canh-noi">
    ${cb.tieuDe ? `<b class="don-tao__canh-tieu">${esc(cb.tieuDe)}</b>` : ""}
    <div class="don-tao__canh-chu">${cb.noiDungHtml || esc(cb.thongDiep || "")}</div>
    ${cb.hanhDongHtml ? `<div class="don-tao__canh-nut">${cb.hanhDongHtml}</div>` : ""}
  </div>`;
}

function _donTaoVeCheDoPhu() {
  const o = $("#donTaoCheDoPhu");
  if (!o) return;
  const the = [];
  if (donTao.deXuatAiId) {
    the.push(`<span class="cvx-the cvx-the--don"><span class="cvx-the__loai">Thay thế đề xuất AI</span>${
      esc(donTao.deXuatAiTieuDe || donTao.deXuatAiId)
    }<button type="button" class="cvx-the__bo" data-don-tao-bo-che-do="dx" aria-label="Bỏ chế độ thay thế đề xuất">✕</button></span>`);
  }
  if (donTao.xacNhanDatThem) {
    the.push('<span class="cvx-the cvx-the--don"><span class="cvx-the__loai">Xác nhận</span>Khách đặt thêm đơn mới'
      + '<button type="button" class="cvx-the__bo" data-don-tao-bo-che-do="them" aria-label="Bỏ xác nhận đặt thêm">✕</button></span>');
  }
  o.hidden = !the.length;
  o.innerHTML = the.join("");
}

function _donTaoVeDanhSachSp() {
  const ds = $("#donTaoDsSp");
  if (ds) {
    if (!donTao.items.length) {
      ds.innerHTML = '<p class="don-tao__trong">Chưa chọn sản phẩm nào. Tìm theo tên hoặc mã SKU ở ô phía trên để thêm vào đơn.</p>';
    } else {
      ds.innerHTML = donTao.items.map((it) => {
        const tonHtml = it.ton_kho != null
          ? `<span class="don-tao__ton${it.ton_kho <= 0 || it.so_luong > it.ton_kho ? " is-thieu" : ""}">${
            it.ton_kho <= 0 ? "Hết hàng" : `Tồn: ${it.ton_kho}`
          }</span>` : "";
        const giaDoiHtml = it.gia_cu != null && it.gia_cu !== it.don_gia
          ? `<span class="don-tao__gia-doi">Giá đổi: <s>${esc(_tienDon(it.gia_cu))}</s> → <b>${esc(_tienDon(it.don_gia))}</b></span>` : "";
        return `<div class="don-tao__sp">
          <div class="don-tao__sp-chinh">
            <div class="don-tao__sp-ten">${esc(it.ten)}</div>
            <div class="don-tao__sp-phu">
              <span>${esc(it.ma)}</span><span>·</span>
              <span>Đơn giá: <b>${esc(_tienDon(it.don_gia))}</b></span>${tonHtml}
            </div>
            ${giaDoiHtml}
          </div>
          <div class="don-tao__sp-phai">
            <div class="don-tao__sl" role="group" aria-label="Số lượng ${esc(it.ten)}">
              <button type="button" class="btn btn--sm btn--ghost don-tao__sl-nut" data-don-sp-giam="${esc(it.ma)}" aria-label="Giảm số lượng ${esc(it.ten)}">−</button>
              <input type="number" class="don-tao__sl-o" min="1" max="999" step="1" inputmode="numeric"
                value="${it.so_luong}" data-don-sp-sl="${esc(it.ma)}" aria-label="Số lượng ${esc(it.ten)}">
              <button type="button" class="btn btn--sm btn--ghost don-tao__sl-nut" data-don-sp-tang="${esc(it.ma)}" aria-label="Tăng số lượng ${esc(it.ten)}">+</button>
            </div>
            <div class="don-tao__thanh-tien">${esc(_tienDon(it.don_gia * it.so_luong))}</div>
            <button type="button" class="btn btn--sm btn--ghost don-tao__xoa" data-don-sp-xoa="${esc(it.ma)}" aria-label="Xóa ${esc(it.ten)}" title="Xóa sản phẩm">✕</button>
          </div>
        </div>`;
      }).join("");
    }
  }
  _capNhatTongDon();
}

function _donTaoLocSp(tuKhoa) {
  const q = _boDauTim(tuKhoa);
  const ds = donTao.danhMuc || [];
  if (!q) return ds.slice(0, 12);
  return ds.filter((sp) => _boDauTim(sp.ma).includes(q) || _boDauTim(sp.ten).includes(q) || _boDauTim(sp.loai).includes(q)).slice(0, 12);
}

function _donTaoVeGoiYSp() {
  const ds = $("#donTaoGoiYSp");
  const o = $("#donTaoTimSp");
  if (!ds || !o) return;
  const mo = document.activeElement === o
    && (donTao.goiY.length > 0 || donTao.dangTaiDanhMuc || !!donTao.loiDanhMuc || (o.value.trim().length > 0 && donTao.daTaiDanhMuc));
  ds.hidden = !mo;
  o.setAttribute("aria-expanded", String(mo));
  if (!mo) { o.removeAttribute("aria-activedescendant"); return; }
  if (donTao.dangTaiDanhMuc) {
    ds.innerHTML = '<li class="don-tao__goi-y-tb">Đang tải danh mục sản phẩm…</li>';
    return;
  }
  if (donTao.loiDanhMuc) {
    ds.innerHTML = `<li class="don-tao__goi-y-tb don-tao__goi-y-tb--loi">${esc(donTao.loiDanhMuc)}
      <button type="button" class="btn btn--sm btn--ghost" data-don-tao-tai-lai="1">Thử lại</button></li>`;
    return;
  }
  if (!donTao.goiY.length) {
    ds.innerHTML = '<li class="don-tao__goi-y-tb">Không tìm thấy sản phẩm khớp tên hoặc mã SKU.</li>';
    return;
  }
  ds.innerHTML = donTao.goiY.map((sp, i) => {
    const ton = sp.ton_kho != null ? (sp.ton_kho <= 0 ? "Hết hàng" : `Tồn: ${sp.ton_kho}`) : "";
    const phu = [sp.ma, sp.dung_tich || "", _tienDon(sp.gia), ton].filter(Boolean).join(" · ");
    return `<li role="option" id="donGoiY${i}" class="cvx-goi-y${i === donTao.chonGoiY ? " is-on" : ""}"
      data-don-sp-chon="${esc(sp.ma)}" aria-selected="${i === donTao.chonGoiY}">
      <b>${esc(sp.ten)}</b><span>${esc(phu)}</span></li>`;
  }).join("");
  if (donTao.chonGoiY >= 0) o.setAttribute("aria-activedescendant", `donGoiY${donTao.chonGoiY}`);
  else o.removeAttribute("aria-activedescendant");
}

function _donTaoThemSp(ma) {
  const sp = (donTao.danhMuc || []).find((x) => x.ma === ma);
  if (!sp) return;
  const donGia = Math.trunc(Number(sp.gia || 0));
  if (!Number.isInteger(donGia) || donGia <= 0) {
    toast(`Sản phẩm «${sp.ten || sp.ma}» chưa có đơn giá hợp lệ.`, true);
    return;
  }
  const daCo = donTao.items.find((x) => x.ma === sp.ma);
  if (daCo) daCo.so_luong = Math.min(999, daCo.so_luong + 1);
  else {
    donTao.items.push({
      ma: sp.ma, ten: sp.ten || sp.ma, don_gia: donGia, so_luong: 1,
      ton_kho: sp.ton_kho != null ? Number(sp.ton_kho) : null, gia_cu: null,
    });
  }
  donTao.xacNhanDatThem = false;
  donTao.goiY = [];
  donTao.chonGoiY = -1;
  const o = $("#donTaoTimSp");
  if (o) o.value = "";
  _donTaoVeGoiYSp();
  _donTaoVeCheDoPhu();
  _donTaoVeDanhSachSp();
  const loi = $("#donTaoLoi");
  if (loi) loi.textContent = "";
}

function _doiSoLuongSp(ma, delta) {
  const it = donTao.items.find((x) => x.ma === ma);
  if (!it) return;
  const moi = Math.max(1, Math.min(999, it.so_luong + delta));
  if (moi === it.so_luong) return;
  it.so_luong = moi;
  donTao.xacNhanDatThem = false;
  _donTaoVeCheDoPhu();
  _donTaoVeDanhSachSp();
}

function _donTaoVeForm(c) {
  const tenKhach = (c.customer_name || "").trim();
  const kenhBadge = typeof srcBadge === "function"
    ? srcBadge(c.channel, c.nen_tang, c.account_channel, c.conv_channel) : esc(c.channel || "");
  const tenTaiKhoan = c.account_name ? ` · ${esc(c.account_name)}` : "";
  $("#donTaoForm").innerHTML = `
    <div class="cvx-tao__dau">
      <h2 class="cvx-tao__ten" id="donTaoTen">Tạo đơn hàng</h2>
      <button type="button" class="btn btn--sm btn--ghost" data-don-tao-dong="1" aria-label="Đóng">✕</button>
    </div>
    <div class="cvx-tao__than">
      <section class="don-tao__nhom">
        <h3 class="don-tao__nhom-tieu">Khách hàng &amp; nguồn đơn</h3>
        <div class="cvx-tao__lk" aria-label="Thông tin hội thoại gắn đơn">
          <span class="cvx-the"><span class="cvx-the__loai">Khách</span>${esc(tenKhach || "Khách hàng")}</span>
          <span class="cvx-the"><span class="cvx-the__loai">Kênh</span>${kenhBadge}${tenTaiKhoan}</span>
        </div>
        <p class="hint don-tao__ghi-chu">Đơn tự động gắn với hội thoại hiện tại; khách hàng và nguồn đơn lấy từ hệ thống, không thể sửa đổi.</p>
      </section>
      <div class="cvx-tao__canh don-tao__canh" id="donTaoCanhBao" role="alert" hidden></div>
      <div class="cvx-tao__lk" id="donTaoCheDoPhu" hidden></div>
      <section class="don-tao__nhom">
        <h3 class="don-tao__nhom-tieu">Thông tin người nhận</h3>
        <div class="don-tao__luoi-hai">
          <label class="field"><span>Họ tên người nhận <em>*</em></span>
            <input name="khach_ten" required maxlength="200" autocomplete="off"
              value="${esc(tenKhach)}" placeholder="Nguyễn Thị Lan"></label>
          <label class="field"><span>Số điện thoại <em>*</em></span>
            <input name="khach_sdt" required maxlength="40" inputmode="tel" autocomplete="off"
              placeholder="0901234567"></label>
        </div>
        <label class="field"><span>Địa chỉ giao hàng <em>*</em></span>
          <textarea name="khach_dia_chi" rows="2" required maxlength="500"
            placeholder="Số nhà, đường, phường/xã, quận/huyện, tỉnh/thành phố"></textarea></label>
        <p class="hint don-tao__ghi-chu">Chỉnh sửa thông tin người nhận chỉ áp dụng cho đơn này, không ghi đè hồ sơ Customer 360.</p>
      </section>
      <section class="don-tao__nhom">
        <h3 class="don-tao__nhom-tieu">Sản phẩm</h3>
        <div class="field cvx-tao__don">
          <span id="donTaoTimSpNhan">Tìm sản phẩm <em class="hint">tên hoặc mã SKU · đơn giá lấy từ danh mục</em></span>
          <div class="cvx-tao__hop">
            <input id="donTaoTimSp" maxlength="100" autocomplete="off"
              placeholder="Tìm sản phẩm theo tên hoặc mã SKU…" aria-labelledby="donTaoTimSpNhan"
              role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="donTaoGoiYSp">
            <ul class="cvx-goi-y-ds" id="donTaoGoiYSp" role="listbox" hidden></ul>
          </div>
        </div>
        <div class="don-tao__sp-ds" id="donTaoDsSp"></div>
      </section>
      <section class="don-tao__nhom">
        <h3 class="don-tao__nhom-tieu">Tổng kết đơn hàng</h3>
        <label class="field"><span>Ghi chú đơn hàng <em class="hint" id="donTaoDemGhiChu">0 / 500</em></span>
          <textarea name="ghi_chu" rows="2" maxlength="500"
            placeholder="Lưu ý giao giờ hành chính, gọi trước khi giao… (không bắt buộc)"></textarea></label>
        <div class="dh-sum-list don-tao__tong">
          <div class="dh-sum-row"><span>Tổng số lượng</span><b id="donTaoTongSl">0 sản phẩm</b></div>
          <div class="dh-sum-row dh-sum-cod"><span>Tổng tiền sản phẩm</span><b id="donTaoTongTien">0đ</b></div>
        </div>
        <label class="don-tao__xac-nhan">
          <input type="checkbox" id="donTaoXacNhan" name="khach_da_xac_nhan">
          <span>Khách hàng đã xác nhận đặt hàng</span>
        </label>
      </section>
    </div>
    <div class="cvx-tao__chan">
      <p class="cvx-tao__loi" id="donTaoLoi" role="alert"></p>
      <button type="button" class="btn btn--ghost" data-don-tao-dong="1">Hủy</button>
      <button type="submit" class="btn btn--primary" id="donTaoGui">Tạo đơn hàng</button>
    </div>`;
  _datCanhBao(null);
  _donTaoVeCheDoPhu();
  _donTaoVeDanhSachSp();
}

/* ---------------- nạp danh mục & tự điền khách ---------------- */

async function _donTaoNapDanhMuc(ep = false) {
  if (!coQuyenDocSanPhamHT()) {
    donTao.loiDanhMuc = "Cần quyền xem sản phẩm & kho (kho.doc) để tải danh mục sản phẩm.";
    donTao.daTaiDanhMuc = false;
    _donTaoVeGoiYSp();
    return;
  }
  if (donTao.dangTaiDanhMuc || (donTao.daTaiDanhMuc && !ep)) return;
  donTao.dangTaiDanhMuc = true;
  donTao.loiDanhMuc = "";
  _donTaoVeGoiYSp();
  try {
    const [spRes, skRes] = await Promise.all([api("/erp/san-pham"), api("/erp/suc-khoe").catch(() => null)]);
    const goc = Array.isArray(spRes && spRes.san_pham) ? spRes.san_pham : [];
    const tonTheoMa = new Map();
    if (String((skRes && skRes.nguon) || "tep").trim().toLowerCase() === "tep") {
      // Ở chế độ tệp cục bộ, bảng `ton_kho` trong PostgreSQL mới là số tồn sống.
      const khoRes = await api("/kho").catch(() => null);
      for (const k of (khoRes && Array.isArray(khoRes.san_pham) ? khoRes.san_pham : [])) {
        if (k && k.ma != null && k.so_luong != null) tonTheoMa.set(String(k.ma), Number(k.so_luong));
      }
    }
    donTao.danhMuc = goc
      .filter((sp) => sp && sp.ma && !sp.ngung_ban && Number(sp.gia) > 0)
      .map((sp) => {
        const ma = String(sp.ma).trim();
        return {
          ma,
          ten: String(sp.ten || ma).trim(),
          loai: String(sp.loai || "").trim(),
          dung_tich: String(sp.dung_tich || "").trim(),
          gia: Math.trunc(Number(sp.gia)),
          ton_kho: tonTheoMa.has(ma) ? tonTheoMa.get(ma) : (sp.ton_kho != null ? Number(sp.ton_kho) : null),
        };
      });
    donTao.daTaiDanhMuc = true;
  } catch (e) {
    donTao.loiDanhMuc = e.message || "Không tải được danh mục sản phẩm.";
  } finally {
    donTao.dangTaiDanhMuc = false;
    const o = $("#donTaoTimSp");
    if (o && document.activeElement === o) {
      donTao.goiY = _donTaoLocSp(o.value);
      donTao.chonGoiY = donTao.goiY.length ? 0 : -1;
    }
    _donTaoVeGoiYSp();
  }
}

async function _donTaoTuDienKhach(c, moSeq) {
  if (!c || !c.contact_id || !(state.toiQuyen && state.toiQuyen.has("khach.doc"))) return;
  try {
    const ct = await api(`/contacts/${encodeURIComponent(c.contact_id)}`);
    if (!donTaoDangMo() || donTao.moSeq !== moSeq || String(donTao.convId) !== String(c.id)) return;
    if (!ct || ct.an_noi_dung) return;
    const f = $("#donTaoForm");
    if (!f) return;
    const dien = (tenO, khoaGoc, giaTri) => {
      const o = f.querySelector(`[name="${tenO}"]`);
      if (o && !donTao.daSua.has(tenO) && giaTri && String(giaTri).trim()) {
        o.value = String(giaTri).trim();
        donTao.goc[khoaGoc] = o.value;
      }
    };
    dien("khach_ten", "ten", ct.display_name);
    if (!ct.pii_masked && ct.phone && !String(ct.phone).includes("*")) dien("khach_sdt", "sdt", ct.phone);
    const tr = ct.profile || ct.truong_khach || ct.custom_fields || {};
    if (!ct.pii_masked && typeof tr === "object" && tr) dien("khach_dia_chi", "dia_chi", tr.dia_chi || tr.dia_chi_giao_hang);
  } catch { /* thiếu quyền hoặc lỗi mạng: giữ ô trống cho nhân viên tự nhập */ }
}

async function donTaoMo(c) {
  if (!c || !htHopLeTaoDon(c)) { toast("Hội thoại này không hỗ trợ tạo đơn thủ công.", true); return; }
  if (!coQuyenTaoDonHT() || !coQuyenDocSanPhamHT()) {
    toast("Bạn cần đủ quyền tạo đơn (don.tao), đọc hội thoại (hoi_thoai.doc) và xem kho (kho.doc).", true);
    return;
  }
  const o = donTaoKhung();
  const seq = ++donTao.moSeq;
  _resetDonTao(c);
  donTao.quayVe = document.activeElement;
  _donTaoVeForm(c);
  o.hidden = false;
  document.body.classList.add("cvx-khoa-cuon");
  setTimeout(() => $("#donTaoTimSp")?.focus(), 0);
  _donTaoNapDanhMuc(true);
  _donTaoTuDienKhach(c, seq);
}

/* ---------------- gửi đơn & xử lý lỗi nghiệp vụ ---------------- */

function _sinhKhoaIdemDon() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return `ui-${crypto.randomUUID()}`;
  return `ui-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

function _vanTayPayloadDon(p) {
  return JSON.stringify({
    conversation_id: p.conversation_id, items: p.items,
    khach_ten: p.khach_ten, khach_sdt: p.khach_sdt, khach_dia_chi: p.khach_dia_chi,
    ghi_chu: p.ghi_chu || "", xac_nhan_dat_them: !!p.xac_nhan_dat_them, de_xuat_ai_id: p.de_xuat_ai_id || null,
  });
}

function _formatLoiPydantic(detail) {
  if (!Array.isArray(detail) || !detail.length) return "";
  const dau = detail[0] || {};
  const loc = Array.isArray(dau.loc) ? dau.loc.slice(1).join(".") : "";
  return loc ? `Trường «${loc}» không hợp lệ: ${dau.msg || "sai định dạng"}` : (dau.msg || "Dữ liệu không hợp lệ.");
}

function _xuLyLoiTaoDon(err, cid) {
  const ct = err && err.chi_tiet;
  const laObj = ct && typeof ct === "object" && !Array.isArray(ct);
  const maLoi = laObj ? String(ct.ma_loi || "") : "";
  const thongDiep = (laObj && ct.thong_diep) || _formatLoiPydantic(ct) || (err && err.message) || "Không tạo được đơn hàng.";
  const xemDon = !!(state.toiQuyen && state.toiQuyen.has("don.doc"));

  if (maLoi === "CAN_TIEP_QUAN") {
    const nhanDuoc = !!(state.toiQuyen && state.toiQuyen.has("hoi_thoai.nhan"));
    _datCanhBao({
      tieuDe: "Cần tiếp quản hội thoại trước khi tạo đơn",
      thongDiep,
      hanhDongHtml: nhanDuoc
        ? '<button type="button" class="btn btn--sm btn--primary" data-don-tao-tiep-quan="1">Tiếp quản hội thoại</button>'
        : '<span class="hint">Liên hệ quản lý hoặc nhân viên có quyền nhận hội thoại để tiếp quản trước.</span>',
    });
    return;
  }
  if (maLoi === "GIA_THAY_DOI") {
    const hienHanh = Array.isArray(ct.items_hien_hanh) ? ct.items_hien_hanh : [];
    const lech = Array.isArray(ct.items_lech_gia) ? ct.items_lech_gia : [];
    const giaMoiTheoMa = new Map(hienHanh.map((x) => [String(x.ma), Math.trunc(Number(x.don_gia_hien_hanh))]));
    for (const it of donTao.items) {
      if (giaMoiTheoMa.has(it.ma)) {
        const moi = giaMoiTheoMa.get(it.ma);
        if (moi !== it.don_gia) it.gia_cu = it.don_gia;
        it.don_gia = moi;
      }
      const spDm = donTao.danhMuc.find((x) => x.ma === it.ma);
      if (spDm && giaMoiTheoMa.has(it.ma)) spDm.gia = giaMoiTheoMa.get(it.ma);
    }
    const cb = $("#donTaoXacNhan");
    if (cb) cb.checked = false;
    donTao.idem = { key: null, vanTay: null };
    const dongLech = lech.map((x) => `<li><b>${esc(x.ten || x.ma)}</b>: ${esc(_tienDon(x.don_gia_xac_nhan))} → <b>${esc(_tienDon(x.don_gia_hien_hanh))}</b></li>`).join("");
    const tongHtml = ct.tong_tien_hien_hanh != null ? `<div>Tổng tiền hiện hành: <b>${esc(_tienDon(ct.tong_tien_hien_hanh))}</b></div>` : "";
    _donTaoVeDanhSachSp();
    _datCanhBao({
      tieuDe: "Giá sản phẩm đã thay đổi",
      noiDungHtml: `${esc(thongDiep)}${dongLech ? `<ul class="don-tao__canh-ds">${dongLech}</ul>` : ""}${tongHtml}`
        + '<div class="don-tao__canh-phu">Đã cập nhật giá mới vào biểu mẫu. Hãy xác nhận lại với khách và tích lại ô xác nhận trước khi gửi.</div>',
    });
    return;
  }
  if (maLoi === "KHONG_DU_TON_KHO") {
    if (laObj && ct.ma && ct.ton_kho != null) {
      const ton = Number(ct.ton_kho);
      const it = donTao.items.find((x) => x.ma === String(ct.ma));
      if (it) it.ton_kho = ton;
      const spDm = donTao.danhMuc.find((x) => x.ma === String(ct.ma));
      if (spDm) spDm.ton_kho = ton;
      _donTaoVeDanhSachSp();
    }
    _datCanhBao({ tieuDe: "Không đủ tồn kho", thongDiep, nguyHiem: true });
    return;
  }
  if (maLoi === "TRUNG_DON_GAN_DAY") {
    const dt = (laObj && ct.don_trung) || {};
    const nutXem = xemDon && dt.id
      ? `<button type="button" class="btn btn--sm btn--ghost" data-don-tao-mo-don="${esc(dt.id)}">Xem đơn ${esc(dt.ma_don || "")}</button>` : "";
    _datCanhBao({
      tieuDe: "Phát hiện đơn hàng trùng gần đây",
      noiDungHtml: `${esc(thongDiep)}${dt.ma_don
        ? `<div class="don-tao__canh-phu">Đơn hiện có: <b>${esc(dt.ma_don)}</b> · ${esc(_nhanTrangThaiDon(dt.trang_thai))} · ${esc(_tienDon(dt.tong_tien))}${dt.created_at ? ` · ${esc(clock(dt.created_at))}` : ""}</div>` : ""}`,
      hanhDongHtml: `${nutXem}<button type="button" class="btn btn--sm btn--primary" data-don-tao-dat-them="1">Xác nhận khách đặt thêm đơn mới</button>`,
    });
    return;
  }
  if (maLoi === "TRUNG_DE_XUAT_AI") {
    const dx = (laObj && ct.de_xuat_trung) || {};
    const nutList = ['<button type="button" class="btn btn--sm btn--ghost" data-don-tao-dong="1">Đóng form để duyệt/từ chối đề xuất</button>'];
    if (dx.order_id && xemDon) nutList.push(`<button type="button" class="btn btn--sm btn--ghost" data-don-tao-mo-don="${esc(dx.order_id)}">Xem đơn chờ duyệt</button>`);
    else if (dx.id) nutList.push(`<button type="button" class="btn btn--sm btn--primary" data-don-tao-thay-dx="${esc(dx.id)}" data-don-tao-thay-tieu="${esc(dx.tieu_de || "Đề xuất AI")}">Tạo đơn thay thế đề xuất này</button>`);
    nutList.push('<button type="button" class="btn btn--sm btn--ghost" data-don-tao-dat-them="1">Xác nhận khách đặt thêm đơn mới</button>');
    _datCanhBao({
      tieuDe: "Đang có đề xuất tạo đơn của AI chờ duyệt",
      noiDungHtml: `${esc(thongDiep)}${dx.tieu_de
        ? `<div class="don-tao__canh-phu">Đề xuất: <b>${esc(dx.tieu_de)}</b>${dx.tong_tien != null ? ` · ${esc(_tienDon(dx.tong_tien))}` : ""}${dx.tao_luc ? ` · ${esc(clock(dx.tao_luc))}` : ""}</div>` : ""}`,
      hanhDongHtml: nutList.join(""),
    });
    return;
  }
  if (maLoi === "DE_XUAT_DA_CO_DON") {
    const oid = laObj && ct.order_id ? String(ct.order_id) : "";
    donTao.deXuatAiId = null;
    donTao.deXuatAiTieuDe = "";
    _donTaoVeCheDoPhu();
    _datCanhBao({
      tieuDe: "Đề xuất AI đã gắn với một đơn chờ duyệt",
      thongDiep,
      hanhDongHtml: xemDon && oid
        ? `<button type="button" class="btn btn--sm btn--primary" data-don-tao-mo-don="${esc(oid)}">Mở đơn hàng chờ duyệt</button>` : "",
    });
    return;
  }
  if (maLoi === "IDEMPOTENCY_XUNG_DOT") {
    // Tuyệt đối KHÔNG tự sinh khóa mới hay tự gửi lại.
    _datCanhBao({
      tieuDe: "Xung đột khóa chống trùng",
      thongDiep: `${thongDiep} Vui lòng kiểm tra lại danh sách đơn hàng của hội thoại trước khi thao tác tiếp.`,
      nguyHiem: true,
    });
    return;
  }
  if (maLoi === "ERP_TU_CHOI") {
    const oid = laObj && ct.order_id ? String(ct.order_id) : "";
    const maDon = laObj && ct.ma_don ? String(ct.ma_don) : "";
    if (typeof taiDonHoiThoai === "function") taiDonHoiThoai(cid, true);
    _datCanhBao({
      tieuDe: maDon ? `ERP từ chối đơn ${maDon} (đã chuyển Đã huỷ)` : "ERP từ chối đơn hàng",
      thongDiep: `${thongDiep} Đơn đã được chuyển sang trạng thái Đã huỷ và hoàn lại tồn kho; không tự tạo lại.`,
      nguyHiem: true,
      hanhDongHtml: xemDon && oid
        ? `<button type="button" class="btn btn--sm btn--ghost" data-don-tao-mo-don="${esc(oid)}">Xem đơn ${esc(maDon || "")}</button>` : "",
    });
    return;
  }
  const laLoiMang = !(err && err.ma);
  _datCanhBao({
    tieuDe: laLoiMang ? "Chưa xác định được kết quả do lỗi mạng" : err.ma === 503 ? "Dịch vụ tạm thời gián đoạn" : "Không thể tạo đơn hàng",
    thongDiep: laLoiMang
      ? `${thongDiep}. Bạn có thể bấm «Tạo đơn hàng» lại — hệ thống giữ nguyên khóa chống trùng để không tạo đơn lặp.`
      : thongDiep,
    nguyHiem: true,
  });
}

async function donTaoGui() {
  if (donTao.dangGui || !donTaoDangMo()) return;
  const f = $("#donTaoForm");
  const loi = $("#donTaoLoi");
  const nut = $("#donTaoGui");
  if (!f || !loi || !nut) return;
  loi.textContent = "";
  const bao = (msg, el) => { loi.textContent = msg; el?.focus(); };

  if (!donTao.convId || String(state.openConv || "") !== String(donTao.convId)) {
    return bao("Hội thoại hiện tại đã thay đổi. Vui lòng đóng và mở lại biểu mẫu tạo đơn.");
  }
  const ten = (f.querySelector('[name="khach_ten"]')?.value || "").trim();
  const sdt = (f.querySelector('[name="khach_sdt"]')?.value || "").trim();
  const diaChi = (f.querySelector('[name="khach_dia_chi"]')?.value || "").trim();
  const ghiChu = (f.querySelector('[name="ghi_chu"]')?.value || "").trim();
  const xacNhan = !!f.querySelector('[name="khach_da_xac_nhan"]')?.checked;

  if (!ten) return bao("Nhập họ tên người nhận.", f.querySelector('[name="khach_ten"]'));
  if (sdt.replace(/\D/g, "").length < 9) return bao("Số điện thoại người nhận chưa hợp lệ (ít nhất 9 chữ số).", f.querySelector('[name="khach_sdt"]'));
  if (diaChi.length < 12) return bao("Nhập địa chỉ giao hàng đầy đủ (ít nhất 12 ký tự).", f.querySelector('[name="khach_dia_chi"]'));
  if (!donTao.items.length) return bao("Chọn ít nhất 1 sản phẩm vào đơn hàng.", $("#donTaoTimSp"));
  for (const it of donTao.items) {
    const oSl = f.querySelector(`[data-don-sp-sl="${CSS.escape(it.ma)}"]`);
    const raw = oSl ? oSl.value.trim() : String(it.so_luong);
    const sl = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isInteger(sl) || sl < 1 || sl > 999) {
      return bao(`Số lượng của «${it.ten}» phải là số nguyên từ 1 đến 999.`, oSl);
    }
    it.so_luong = sl;
  }
  if (ghiChu.length > 500) return bao("Ghi chú đơn hàng tối đa 500 ký tự.", f.querySelector('[name="ghi_chu"]'));
  if (!xacNhan) return bao("Cần xác nhận «Khách hàng đã xác nhận đặt hàng» trước khi tạo đơn.", $("#donTaoXacNhan"));

  const { tongTien } = _donTaoTongHop();
  const payload = {
    conversation_id: donTao.convId,
    items: donTao.items.map((it) => ({ ma: it.ma, so_luong: Math.trunc(it.so_luong), don_gia_xac_nhan: Math.trunc(it.don_gia) })),
    khach_ten: ten, khach_sdt: sdt, khach_dia_chi: diaChi,
    khach_da_xac_nhan: true, ghi_chu: ghiChu || null,
    tong_tien_xac_nhan: Math.trunc(tongTien),
    xac_nhan_dat_them: Boolean(donTao.xacNhanDatThem),
    de_xuat_ai_id: donTao.deXuatAiId || null,
  };
  const vanTay = _vanTayPayloadDon(payload);
  if (!donTao.idem.key || donTao.idem.vanTay !== vanTay) {
    donTao.idem = { key: _sinhKhoaIdemDon(), vanTay };
  }
  const khoaIdem = donTao.idem.key;
  payload.khoa_chong_trung = khoaIdem;

  const cid = donTao.convId;
  donTao.dangGui = true;
  nut.disabled = true;
  nut.textContent = "Đang tạo đơn…";
  _datCanhBao(null);

  try {
    const kq = await api("/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": khoaIdem },
      body: JSON.stringify(payload),
    });
    state.donHT = state.donHT || {};
    state.donHT[cid] = { ...(state.donHT[cid] || {}), vuaTao: kq };
    const laChoDongBo = kq && kq.trang_thai === "cho_dong_bo";
    const maDon = (kq && kq.ma_don) || "";
    if (kq && kq.idempotent_replay) {
      toast(laChoDongBo
        ? `Đơn ${maDon} đã được ghi nhận trước đó — ${kq.canh_bao || "đang chờ đồng bộ ERPNext."}`
        : `Đơn ${maDon} đã được ghi nhận trước đó.`);
    } else if (laChoDongBo) {
      toast(`Đã tạo đơn ${maDon}. ${kq.canh_bao || "Đơn đã giữ tồn kho và đang chờ đồng bộ ERPNext."}`);
    } else {
      toast(`Đã tạo đơn ${maDon} thành công.`);
    }
    donTaoDong(true);
    if (typeof taiDonHoiThoai === "function") await taiDonHoiThoai(cid, true);
    if (state.openConv === cid && typeof moChiTietHT === "function" && state.moChiTietHT !== cid) {
      moChiTietHT(cid);
    }
  } catch (err) {
    if (!donTaoDangMo() || donTao.convId !== cid) return;
    _xuLyLoiTaoDon(err, cid);
  } finally {
    donTao.dangGui = false;
    const nutSau = $("#donTaoGui");
    if (nutSau) { nutSau.disabled = false; nutSau.textContent = "Tạo đơn hàng"; }
  }
}

/* ---------------- gắn sự kiện ---------------- */

function donTaoBatSuKien(o) {
  o.addEventListener("submit", (e) => { e.preventDefault(); donTaoGui(); });
  // Giữ focus ổn định khi bấm chọn sản phẩm trong dropdown (tránh blur đóng trước click).
  o.addEventListener("mousedown", (e) => { if (e.target.closest("[data-don-sp-chon]")) e.preventDefault(); });

  o.addEventListener("click", async (e) => {
    if (e.target.closest("[data-don-tao-dong]")) { donTaoYeuCauDong(); return; }
    const chon = e.target.closest("[data-don-sp-chon]");
    if (chon) { _donTaoThemSp(chon.dataset.donSpChon); return; }
    const giam = e.target.closest("[data-don-sp-giam]");
    if (giam) { _doiSoLuongSp(giam.dataset.donSpGiam, -1); return; }
    const tang = e.target.closest("[data-don-sp-tang]");
    if (tang) { _doiSoLuongSp(tang.dataset.donSpTang, 1); return; }
    const xoa = e.target.closest("[data-don-sp-xoa]");
    if (xoa) {
      donTao.items = donTao.items.filter((x) => x.ma !== xoa.dataset.donSpXoa);
      donTao.xacNhanDatThem = false;
      _donTaoVeCheDoPhu();
      _donTaoVeDanhSachSp();
      return;
    }
    if (e.target.closest("[data-don-tao-tai-lai]")) { _donTaoNapDanhMuc(true); return; }
    const nutTiepQuan = e.target.closest("[data-don-tao-tiep-quan]");
    if (nutTiepQuan && donTao.convId) {
      nutTiepQuan.disabled = true;
      const cid = donTao.convId;
      const ver = (state.convDangMo && String(state.convDangMo.id) === cid ? state.convDangMo.version : donTao.conv?.version) || 1;
      try {
        await api(`/inbox/conversations/${encodeURIComponent(cid)}/takeover`, {
          method: "POST",
          body: JSON.stringify({ expected_version: ver, reason: "Nhân viên tiếp quản để tạo đơn hàng thủ công" }),
        });
        toast("Bạn đang tiếp quản hội thoại này. Bấm «Tạo đơn hàng» để tiếp tục.");
        _datCanhBao(null);
        if (typeof loadThread === "function") await loadThread(cid);
      } catch (err) { toast(err.message, true); nutTiepQuan.disabled = false; }
      return;
    }
    if (e.target.closest("[data-don-tao-dat-them]")) {
      donTao.xacNhanDatThem = true;
      donTao.deXuatAiId = null;
      donTao.deXuatAiTieuDe = "";
      donTao.idem = { key: null, vanTay: null };
      _datCanhBao(null);
      _donTaoVeCheDoPhu();
      toast("Đã bật xác nhận đặt thêm đơn mới. Bấm «Tạo đơn hàng» để gửi.");
      return;
    }
    const thayDx = e.target.closest("[data-don-tao-thay-dx]");
    if (thayDx) {
      donTao.deXuatAiId = thayDx.dataset.donTaoThayDx;
      donTao.deXuatAiTieuDe = thayDx.dataset.donTaoThayTieu || "Đề xuất AI";
      donTao.xacNhanDatThem = false;
      donTao.idem = { key: null, vanTay: null };
      _datCanhBao(null);
      _donTaoVeCheDoPhu();
      toast("Đã chọn tạo đơn thay thế đề xuất AI. Bấm «Tạo đơn hàng» để gửi.");
      return;
    }
    const boCd = e.target.closest("[data-don-tao-bo-che-do]");
    if (boCd) {
      if (boCd.dataset.donTaoBoCheDo === "dx") { donTao.deXuatAiId = null; donTao.deXuatAiTieuDe = ""; }
      else donTao.xacNhanDatThem = false;
      donTao.idem = { key: null, vanTay: null };
      _donTaoVeCheDoPhu();
      return;
    }
    const moDon = e.target.closest("[data-don-tao-mo-don]");
    if (moDon) {
      const oid = moDon.dataset.donTaoMoDon;
      donTaoDong(true);
      if (oid && typeof doiMan === "function") {
        doiMan("donhang");
        if (typeof dhTaiChiTiet === "function") dhTaiChiTiet(oid, true);
      }
    }
  });

  o.addEventListener("input", (e) => {
    const t = e.target;
    const loi = $("#donTaoLoi");
    if (loi && loi.textContent) loi.textContent = "";
    if (t.name && ["khach_ten", "khach_sdt", "khach_dia_chi"].includes(t.name)) { donTao.daSua.add(t.name); return; }
    if (t.name === "ghi_chu") {
      const dem = $("#donTaoDemGhiChu");
      if (dem) dem.textContent = `${t.value.length} / 500`;
      return;
    }
    if (t.id === "donTaoTimSp") {
      donTao.goiY = _donTaoLocSp(t.value);
      donTao.chonGoiY = donTao.goiY.length ? 0 : -1;
      _donTaoVeGoiYSp();
      return;
    }
    if (t.matches("[data-don-sp-sl]")) {
      const it = donTao.items.find((x) => x.ma === t.dataset.donSpSl);
      if (!it) return;
      const raw = t.value.trim();
      const sl = Number(raw);
      if (raw && /^\d+$/.test(raw) && sl >= 1 && sl <= 999) {
        it.so_luong = sl;
        donTao.xacNhanDatThem = false;
        const dong = t.closest(".don-tao__sp");
        const ttEl = dong?.querySelector(".don-tao__thanh-tien");
        if (ttEl) ttEl.textContent = _tienDon(it.don_gia * it.so_luong);
        const tonEl = dong?.querySelector(".don-tao__ton");
        if (tonEl && it.ton_kho != null) tonEl.classList.toggle("is-thieu", it.ton_kho <= 0 || it.so_luong > it.ton_kho);
        _capNhatTongDon();
        _donTaoVeCheDoPhu();
      }
    }
  });

  o.addEventListener("change", (e) => {
    if (e.target.id === "donTaoXacNhan") {
      const loi = $("#donTaoLoi");
      if (loi) loi.textContent = "";
      return;
    }
    if (!e.target.matches("[data-don-sp-sl]")) return;
    const it = donTao.items.find((x) => x.ma === e.target.dataset.donSpSl);
    if (!it) return;
    const sl = Math.trunc(Number(e.target.value));
    it.so_luong = Number.isFinite(sl) ? Math.max(1, Math.min(999, sl)) : 1;
    _donTaoVeDanhSachSp();
  });

  o.addEventListener("focusin", (e) => {
    if (e.target.id !== "donTaoTimSp") return;
    if (!donTao.daTaiDanhMuc && !donTao.dangTaiDanhMuc) _donTaoNapDanhMuc(false);
    donTao.goiY = _donTaoLocSp(e.target.value);
    donTao.chonGoiY = donTao.goiY.length ? 0 : -1;
    _donTaoVeGoiYSp();
  });

  o.addEventListener("focusout", (e) => {
    if (e.target.id !== "donTaoTimSp") return;
    setTimeout(() => {
      const ds = $("#donTaoGoiYSp");
      if (document.activeElement !== e.target && ds && !ds.contains(document.activeElement)) {
        donTao.goiY = [];
        donTao.chonGoiY = -1;
        _donTaoVeGoiYSp();
      }
    }, 160);
  });

  o.addEventListener("keydown", (e) => {
    if (e.target.id !== "donTaoTimSp" || !donTao.goiY.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = donTao.goiY.length;
      donTao.chonGoiY = (donTao.chonGoiY + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      _donTaoVeGoiYSp();
    } else if (e.key === "Enter" && donTao.chonGoiY >= 0) {
      e.preventDefault();
      _donTaoThemSp(donTao.goiY[donTao.chonGoiY].ma);
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      donTao.goiY = [];
      donTao.chonGoiY = -1;
      _donTaoVeGoiYSp();
    }
  });
}

/* Nút mở Drawer "+ Tạo đơn" từ khu vực Đơn hàng trong panel Chi tiết hội thoại. */
document.addEventListener("click", (ev) => {
  if (!ev.target.closest("[data-tao-don-ht]")) return;
  if (state.convDangMo) donTaoMo(state.convDangMo);
});

/* Đóng bằng Esc ưu tiên Drawer tạo đơn trước `#convo-drawer`, nhường `hoiHop`. */
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape" || (typeof hoiDangMo !== "undefined" && hoiDangMo) || !donTaoDangMo()) return;
  ev.preventDefault();
  ev.stopImmediatePropagation();
  donTaoYeuCauDong();
});
/* ---------------- tên kênh ----------------
   Bảng "Khách đến từ đâu" (`/api/analytics/khach`) đã gỡ khỏi màn ngày
   20.11.2026: nó đếm "tự xử lý" theo `status = 'auto'`, đúng con số tô
   hồng mà màn Phân tích thay bằng số đếm theo sự kiện. */
const KENH_TEN = {
  zalocrm: "Zalo cá nhân", chatwoot: "Kênh tương thích", facebook: "Facebook",
  instagram: "Instagram", whatsapp: "WhatsApp", web: "Website", email: "Email",
};

/* ---------------- các hệ thống đang chạy ---------------- */

/* Màn vận hành chỉ hiển thị các dịch vụ thuộc sản phẩm hiện tại. Connector
   tương thích cũ vẫn có thể chạy ở backend trong giai đoạn chuyển đổi nhưng
   không được biến thành một ứng dụng con hay thương hiệu trên dashboard. */
/* `dangCho` = NGƯỜI vừa bấm nút, đang đợi và cần phản hồi ngay.
   Vòng làm mới 6 giây gọi hàm này KHÔNG kèm cờ, và phải vẽ đè im lặng.

   Bản đầu gán ô chờ vô điều kiện: cứ 6 giây panel trắng xoá rồi hiện lại
   sau khi dò xong 5 dịch vụ. Đó là cái nhấp nháy người dùng nhìn thấy. */
async function loadHeThong(dangCho = false) {
  const box = $("#hethong");
  const btn = $("#hethongrun");
  if (btn) btn.disabled = true;
  if (dangCho || !box.innerHTML.trim()) {
    box.innerHTML = '<p class="empty">Đang hỏi từng dịch vụ…</p>';
  }
  try {
    const d = await api("/he-thong");
    const visible = d.dich_vu.filter((x) => !["zalocrm", "chatwoot"].includes(x.ma));
    const running = visible.filter((x) => x.song).length;
    $("#c-hethong").textContent = `${running}/${visible.length}`;
    box.innerHTML = visible.map((x) => `<div class="row">
        <span class="row__flag row__flag--${x.song ? "auto" : "halt"}"></span>
        <div class="row__main">
          <b>${esc(x.ten)}${x.chinh ? " · trang bạn đang xem" : ""}</b>
          <span class="row__sub">${esc(x.mo_ta)}
            ${x.nhung_duoc ? "· mở ngay trong đây"
              : x.can_dang_nhap ? "· cần đăng nhập riêng" : ""}</span>
        </div>
        ${x.di_toi_man
          /* Chưa nối được thì KHÔNG có gì để "Mở". Đưa người dùng tới màn
             làm được việc, và nói đúng việc nút làm. Bản đầu render <a href>
             trỏ về chính dashboard: bấm vào trang quay về trang chính, nhìn
             như nút hỏng. */
          ? `<button type="button" class="btn btn--sm" data-di-toi="${esc(x.di_toi_man)}">Cấu hình</button>`
          : !x.song
          ? `<span class="tag tag--halt">không chạy</span>`
          : x.nhung_duoc
            /* Nhúng được thì mở NGAY TRONG dashboard. Nút mở tab mới vẫn
               giữ bên cạnh: iframe hỏng thì người vận hành phải còn một
               đường vào, nếu không một lỗi giao diện thành mất quyền
               truy cập cả hệ thống con. */
            ? `<button type="button" class="btn btn--sm" data-mo-trong="${esc(x.ma)}">Mở</button>
               <a class="btn btn--sm btn--ghost" href="${esc(x.url)}" target="_blank" rel="noopener" title="Mở tab mới">↗</a>`
            : `<a class="btn btn--sm" href="${esc(x.url)}" target="_blank" rel="noopener">Mở</a>`}
      </div>`).join("");
    $("#hethongvisao").textContent = "Các thành phần vận hành dùng chung một dashboard, cùng xác thực và nhật ký kiểm toán.";
  } catch (e) {
    box.innerHTML = `<p class="empty">Không kiểm được: ${esc(e.message)}</p>`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* Bọc trong arrow function, KHÔNG gán thẳng `loadHeThong`: gán thẳng thì
   tham số đầu là đối tượng Event — truthy, nên nó vô tình chạy đúng. Dựa
   vào tình cờ là thứ hỏng ở lần refactor sau. */
$("#hethongrun")?.addEventListener("click", () => loadHeThong(true));

/* Bấm "Mở" ở màn Hệ thống -> nhảy sang màn Kết nối và mở đúng app đó.
   Gắn trên vùng chứa chứ không trên từng nút: danh sách dựng lại sau mỗi
   lần Kiểm tra, và listener gắn trên nút cũ thì chết theo nút cũ. */
/* Nút "Cấu hình" của mục chưa nối: chuyển sang màn tương ứng trong chính
   dashboard, không mở tab mới. Gắn trên vùng chứa vì danh sách được dựng
   lại sau mỗi lần làm mới. */
$("#hethong")?.addEventListener("click", (e) => {
  const diToi = e.target.closest("[data-di-toi]");
  if (diToi) {
    e.preventDefault();
    doiMan(diToi.dataset.diToi);
    return;
  }
  const nut = e.target.closest("[data-mo-trong]");
  if (!nut) return;
  moManKetNoi(nut.dataset.moTrong);
});

/* ---------------- sức khoẻ hệ thống ---------------- */

/* KHÔNG tự chạy khi mở trang: phép kiểm gọi model thật và mất vài giây.
   Người vận hành bấm khi cần, không phải mỗi lần liếc qua dashboard. */
const HEALTH_TONE = { tot: "auto", canh_bao: "assist", hong: "halt" };
const HEALTH_LABEL = { tot: "Tốt", canh_bao: "Cảnh báo", hong: "Hỏng" };

$("#healthrun")?.addEventListener("click", async () => {
  const box = $("#health");
  const btn = $("#healthrun");
  btn.disabled = true;
  box.innerHTML = '<p class="empty">Đang gọi thật từng dịch vụ…</p>';
  try {
    const d = await api("/suc-khoe");
    box.innerHTML =
      `<div class="row"><span class="row__flag row__flag--${HEALTH_TONE[d.trang_thai]}"></span>
         <div class="row__main"><b>Tổng thể: ${HEALTH_LABEL[d.trang_thai] || d.trang_thai}</b>
         <span class="row__sub">kiểm trong ${d.kiem_trong_ms} ms · agent ${d.agent?.enabled ? "đang chạy" : "đã ngắt"} · chế độ ${esc(d.agent?.mode || "?")}</span></div></div>` +
      d.muc.map((m) => `<div class="row">
         <span class="row__flag row__flag--${HEALTH_TONE[m.trang_thai] || "plain"}"></span>
         <div class="row__main"><b>${esc(m.ten)}</b>
         <span class="row__sub">${esc(m.ghi_chu)}</span></div>
         <span class="tag tag--${HEALTH_TONE[m.trang_thai] || "plain"}">${HEALTH_LABEL[m.trang_thai] || m.trang_thai}</span>
       </div>`).join("");
  } catch (e) {
    box.innerHTML = `<p class="empty">Không kiểm được: ${esc(e.message)}</p>`;
  } finally {
    btn.disabled = false;
  }
});

/* ---------------- tri thức ---------------- */

async function loadDocs() {
  if (!state.knowledgeAccounts) {
    state.knowledgeAccounts = await api("/knowledge/accounts");
    state.knowledgeAccount = state.knowledgeAccount || state.knowledgeAccounts[0]?.id || "";
    const select = $("#knowledge-account");
    select.innerHTML = state.knowledgeAccounts.map((account) =>
      `<option value="${esc(account.id)}">${esc(account.name)} · ${esc(account.channel)}</option>`
    ).join("");
    select.value = state.knowledgeAccount;
    select.addEventListener("change", () => {
      state.knowledgeAccount = select.value;
      $('#probeform [name="account_id"]').value = select.value;
      loadDocs();
    });
  }
  $('#probeform [name="account_id"]').value = state.knowledgeAccount || "";
  if (!state.knowledgeAccount) {
    $("#docs").innerHTML = '<p class="empty">Bạn chưa được cấp tài khoản kênh để quản lý tri thức.</p>';
    return;
  }
  const docs = await api(`/knowledge?account_id=${encodeURIComponent(state.knowledgeAccount)}`);
  $("#c-trithuc").textContent = docs.length;
  const canEdit = state.toiQuyen && state.toiQuyen.has("cau_hinh.sua");
  $("#docs").innerHTML = docs.length ? docs.map((d) => `<div class="row">
      <span class="row__flag row__flag--${d.status === "published" ? "auto" : "assist"}"></span>
      <span class="row__body">
        <span class="row__title">${esc(d.title)}
          <span class="tag tag--${d.status === "published" ? "auto" : "assist"}">${d.status === "published" ? `Published v${d.published_version}` : "Draft"}</span>
        </span>
        <span class="row__sub">${d.chunks} đoạn · ${d.draft_version ? `Draft v${d.draft_version} · index ${esc(d.index_status)}` : "không có Draft"}${d.index_error ? ` · ${esc(d.index_error)}` : ""}</span>
      </span>
      <span class="row__side">
        <span class="row__nut">
          ${canEdit ? `<button type="button" class="btn btn--sm" data-doc-edit="${d.id}">Sửa Draft</button>` : ""}
          ${canEdit && d.draft_version_id && d.index_status === "ready" ? `<button type="button" class="btn btn--sm btn--go" data-doc-publish="${d.id}" data-version="${d.draft_version_id}">Publish v${d.draft_version}</button>` : ""}
          <button type="button" class="btn btn--sm" data-doc-history="${d.id}" data-published="${d.published_version_id || ""}">Lịch sử</button>
          ${canEdit ? `<button type="button" class="btn btn--sm btn--halt" data-doc-archive="${d.id}">Lưu trữ</button>` : ""}
        </span>
        <span class="row__time">${clock(d.updated_at)}</span>
      </span>
    </div>`).join("")
    : '<p class="empty">Chưa có tài liệu. Tài liệu mới sẽ ở Draft cho tới khi được Publish.</p>';

  $$('[data-doc-edit]').forEach((b) =>
    b.addEventListener("click", async () => {
      const d = await api(`/knowledge/${b.dataset.docEdit}?account_id=${encodeURIComponent(state.knowledgeAccount)}`);
      const f = $("#docform");
      f.elements.document_id.value = d.id;
      f.elements.title.value = d.title;
      f.elements.text.value = d.draft_content || d.published_content || "";
      $("#docsave").textContent = d.draft_version ? `Lưu Draft v${d.draft_version}` : "Tạo Draft mới";
      f.elements.title.focus();
    })
  );
  $$('[data-doc-publish]').forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    try {
      const r = await api(`/knowledge/${b.dataset.docPublish}/publish`, {
        method: "POST",
        body: JSON.stringify({ account_id: state.knowledgeAccount, version_id: b.dataset.version }),
      });
      toast(r.already_published ? "Phiên bản này đã Published trước đó." : `Đã Publish v${r.version}.`);
      await loadDocs();
    } catch (e) { toast(e.message, true); }
    finally { b.disabled = false; }
  }));
  $$('[data-doc-history]').forEach((b) => b.addEventListener("click", async () => {
    const versions = await api(`/knowledge/${b.dataset.docHistory}/versions?account_id=${encodeURIComponent(state.knowledgeAccount)}`);
    $("#docversions").innerHTML = `<h3 class="panel__head">Lịch sử phiên bản</h3>` + versions.map((v) => `<div class="row">
      <span class="row__flag row__flag--${v.status === "published" ? "auto" : v.status === "draft" ? "assist" : "plain"}"></span>
      <span class="row__body"><span class="row__title">v${v.version} · ${esc(v.status)}</span>
        <span class="row__sub">${v.chunk_count} đoạn · index ${esc(v.index_status)} · ${esc(v.content).slice(0, 180)}</span></span>
      <span class="row__side">${canEdit && ["published", "superseded"].includes(v.status) && v.id !== b.dataset.published
        ? `<button type="button" class="btn btn--sm" data-doc-rollback="${b.dataset.docHistory}" data-version="${v.id}">Rollback từ v${v.version}</button>` : ""}
        <span class="row__time">${clock(v.published_at || v.created_at)}</span></span>
    </div>`).join("");
    $$('[data-doc-rollback]').forEach((button) => button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const r = await api(`/knowledge/${button.dataset.docRollback}/rollback`, {
          method: "POST",
          body: JSON.stringify({ account_id: state.knowledgeAccount, version_id: button.dataset.version }),
        });
        toast(`Đã rollback thành Published v${r.version}.`);
        $("#docversions").innerHTML = "";
        await loadDocs();
      } catch (e) { toast(e.message, true); }
      finally { button.disabled = false; }
    }));
  }));
  $$('[data-doc-archive]').forEach((b) => b.addEventListener("click", async () => {
    /* Hỏi trước khi lưu trữ: tài liệu tri thức là CĂN CỨ agent dùng để trả
     * lời. Bấm trượt là agent mất căn cứ — nó không nói sai, nó chuyển người
     * ở mọi câu lẽ ra tự trả lời được, và không ai nhìn ra vì sao. */
    const ten = b.closest(".row")?.querySelector(".row__title")?.firstChild?.textContent || "tài liệu này";
    if (!confirm(`Lưu trữ "${ten.trim()}"?\n\n`
        + "Agent sẽ thôi dùng nó làm căn cứ trả lời. Lịch sử phiên bản vẫn được giữ.")) return;
    b.disabled = true;
    try {
      await api(`/knowledge/${b.dataset.docArchive}?account_id=${encodeURIComponent(state.knowledgeAccount)}`, { method: "DELETE" });
      toast("Đã lưu trữ tài liệu; lịch sử vẫn được bảo toàn.");
      await loadDocs();
    } catch (e) {
      toast(e.message, true);
      b.disabled = false;
    }
  }));
}

$("#docform").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  const documentId = f.get("document_id");
  const button = $("#docsave");
  button.disabled = true;
  toast("Đang lưu Draft và tạo embedding…");
  try {
    const r = await api(documentId ? `/knowledge/${documentId}/draft` : "/knowledge", {
      method: documentId ? "PUT" : "POST",
      body: JSON.stringify({ account_id: f.get("account_id"), title: f.get("title"), text: f.get("text") }),
    });
    toast(`Đã lưu Draft v${r.version} (${r.chunks} đoạn). Chưa dùng trong RAG cho tới khi Publish.`);
    ev.target.reset();
    ev.target.elements.account_id.value = state.knowledgeAccount;
    $("#docsave").textContent = "Lưu Draft";
    await loadDocs();
  } catch (e) { toast(e.message, true); }
  finally { button.disabled = false; }
});

$("#docnew").addEventListener("click", () => {
  const f = $("#docform");
  f.reset();
  f.elements.account_id.value = state.knowledgeAccount || "";
  $("#docsave").textContent = "Lưu Draft";
});

$("#probeform").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const q = new FormData(ev.target).get("question");
  try {
    const r = await api("/knowledge/probe", {
      method: "POST", body: JSON.stringify({ account_id: state.knowledgeAccount, question: q }),
    });
    $("#probe").innerHTML = r.hits.length ? r.hits.map((h) => `<div class="row">
        <span class="row__flag row__flag--spend"></span>
        <span class="row__body">
          <span class="row__title">${esc(h.doc)} · v${h.version}</span>
          <span class="row__sub">${esc(h.excerpt)} · chunk ${esc(h.chunk_id || "—")}</span>
        </span>
        <span class="row__side"><span class="probe__score">${h.score.toFixed(3)}</span></span>
      </div>`).join("")
      : '<p class="empty">Không tìm thấy đoạn nào đủ khớp. Agent sẽ chuyển câu này cho người.</p>';
  } catch (e) { toast(e.message, true); }
});

/* ==================== Hộp thoại nhập chung ====================
 *
 * Thay cho prompt() của trình duyệt. prompt() có đúng một ô chữ: không
 * nhãn, không ô số, không ô ngày, không kiểm gì; hỏi hai thứ là hai hộp
 * nối nhau, bấm Huỷ ở hộp sau là mất hộp trước — đo được ở Tạo việc, Nhập
 * kho, Kiểm kê, Gộp khách, Đo bài đăng. Một hộp cho cả app, dựng ô theo mô
 * tả; dùng lại lớp phủ `.cong` của màn đăng nhập nên chỉ có MỘT kiểu hộp
 * thoại. Trả Promise<obj|null>: null là người dùng thôi.
 *
 *   hoiHop({ tieu_de, phu, truong: [{ name, label, type, value, required,
 *            placeholder, hint, min, max, step, maxlength, minlength,
 *            options, rows }],
 *            nut, nguy_hiem,
 *            // --- hộp XÁC NHẬN (thêm 25.11.2026, UX-12-04 / UX-13-05) ---
 *            anh_huong,     // [chuỗi] — "Điều sẽ xảy ra", liệt kê từng dòng
 *            canh_bao,      // chuỗi | { tieu_de, muc: [chuỗi] } — khung đỏ nổi bật
 *            go_xac_nhan,   // chuỗi phải GÕ LẠI đúng mới bấm được nút chính
 *            bi_mat,        // chuỗi hiện MỘT lần (mật khẩu tạm) kèm nút Chép
 *            nut_huy,       // chữ nút thôi (mặc định "← Quay lại")
 *            an_huy })      // không có lối thôi (hộp chỉ để đọc bí mật)
 *
 * Mọi tham số mới đều tuỳ chọn: lời gọi cũ (30+ chỗ) giữ đúng hành vi cũ.
 *
 * VÌ SAO CÓ "ĐIỀU SẼ XẢY RA" THAY CHO "BẠN CÓ CHẮC KHÔNG": câu hỏi có/không
 * không mang thông tin, người ta bấm OK theo phản xạ. "3 người mất các quyền
 * này ngay" thì họ dừng lại. Gõ lại tên chỉ dành cho việc rất khó đảo
 * ngược — dùng ở mọi nơi là thành nghi thức gõ cho xong.
 *
 * Chuỗi nào cũng qua esc(): nội dung cảnh báo hay mang tên người, tên vai
 * trò — thứ người dùng tự đặt.
 */
let hoiDangMo = null;

function hoiVeKhoi({ anh_huong, canh_bao, bi_mat }) {
  const ds = (xs) => `<ul class="cong__ds">${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  let h = "";
  if (canh_bao) {
    const cb = typeof canh_bao === "string" ? { tieu_de: canh_bao } : canh_bao;
    h += `<div class="cong__canh-bao" role="alert"><b>${esc(cb.tieu_de || "")}</b>${
      (cb.muc || []).length ? ds(cb.muc) : ""}</div>`;
  }
  if ((anh_huong || []).length) {
    h += `<div class="cong__anh-huong"><span>Điều sẽ xảy ra</span>${ds(anh_huong)}</div>`;
  }
  if (bi_mat) {
    h += `<div class="cong__bi-mat"><code>${esc(bi_mat)}</code>
      <button type="button" class="btn btn--sm btn--ghost" data-hoi-chep>Chép</button></div>`;
  }
  return h;
}

function hoiHop({ tieu_de, phu = "", truong = [], nut = "Lưu", nguy_hiem = false,
                  anh_huong = null, canh_bao = null, go_xac_nhan = "", bi_mat = "",
                  nut_huy = "← Quay lại", an_huy = false, modal_kho = false, onRender = null }) {
  if (hoiDangMo) hoiDong(null);           // hộp mới thay hộp cũ, không chồng
  const form = $("#hoiform");
  if (form && typeof form._hoiCleanup === "function") {
    form._hoiCleanup();
    form._hoiCleanup = null;
  }
  $("#hoiTen").textContent = tieu_de;
  $("#hoiPhu").textContent = phu;
  $("#hoiPhu").hidden = !phu;
  $("#hoiLoi").textContent = "";
  const khoi = $("#hoiKhoi");
  if (khoi) {
    khoi.innerHTML = hoiVeKhoi({ anh_huong, canh_bao, bi_mat });
    khoi.hidden = !khoi.innerHTML;
  }
  const cacO = [...truong];
  if (go_xac_nhan) {
    cacO.push({ name: "_go_xac_nhan", label: `Gõ “${go_xac_nhan}” để xác nhận`,
             required: true, placeholder: go_xac_nhan });
  }
  $("#hoiTruong").innerHTML = cacO.map((t) => {
    const chung = `name="${esc(t.name)}"${t.required ? " required" : ""}`
      + (t.placeholder ? ` placeholder="${esc(t.placeholder)}"` : "")
      + (t.maxlength ? ` maxlength="${t.maxlength}"` : "")
      + (t.minlength ? ` minlength="${t.minlength}"` : "");
    let o;
    if (t.type === "textarea") {
      o = `<textarea ${chung} rows="${t.rows || 3}">${esc(t.value ?? "")}</textarea>`;
    } else if (t.type === "select") {
      o = `<select ${chung}>${(t.options || []).map((c) =>
        `<option value="${esc(c.value)}"${String(c.value) === String(t.value ?? "") ? " selected" : ""}>${esc(c.label)}</option>`).join("")}</select>`;
    } else {
      o = `<input type="${esc(t.type || "text")}" ${chung} value="${esc(t.value ?? "")}"`
        + (t.min != null ? ` min="${t.min}"` : "") + (t.max != null ? ` max="${t.max}"` : "")
        + (t.step != null ? ` step="${t.step}"` : "")
        + ` autocomplete="${t.type === "password" ? "new-password" : "off"}">`;
    }
    return `<label class="field"${t.hidden ? " hidden" : ""}><span>${esc(t.label)}${
      t.hint ? ` <em class="hint">${esc(t.hint)}</em>` : ""}</span>${o}</label>`;
  }).join("");
  const nutGui = $("#hoiNut");
  nutGui.textContent = nut;
  nutGui.classList.toggle("btn--halt", nguy_hiem);
  nutGui.classList.toggle("btn--primary", !nguy_hiem);
  // Nút chính KHOÁ tới khi gõ đúng — khoá ở đây chứ không chỉ kiểm lúc gửi:
  // nút trông bấm được mà bấm không ăn là nút dạy người ta bấm nhiều lần.
  nutGui.disabled = !!go_xac_nhan;
  $("#hoiform").dataset.goXacNhan = go_xac_nhan || "";
  $("#hoiform").classList.toggle("is-nguy", !!nguy_hiem);
  $("#hoiform").classList.toggle("is-modal-kho", !!modal_kho);
  const dongBtn = $("#hoiDongBtn");
  if (dongBtn) dongBtn.hidden = !modal_kho;
  const huyBtn = $("#hoiHuyBtn");
  if (huyBtn) huyBtn.hidden = !modal_kho;
  const huy = $("#hoiHuy");
  if (huy) { huy.textContent = nut_huy; huy.closest(".cong__note").hidden = !!an_huy || !!modal_kho; }
  if (typeof onRender === "function" && form) {
    const cleanup = onRender(form, { khoi, truongBox: $("#hoiTruong"), nutGui, loiEl: $("#hoiLoi") });
    if (typeof cleanup === "function") form._hoiCleanup = cleanup;
  }
  $("#congHoi").classList.remove("is-off");
  const dau = $("#hoiTruong").querySelector("input:not([hidden]), textarea, select") || nutGui;
  if (dau) setTimeout(() => dau.focus(), 0);
  return new Promise((resolve) => { hoiDangMo = resolve; });
}

function hoiDong(gia_tri) {
  const form = $("#hoiform");
  if (form && typeof form._hoiCleanup === "function") {
    form._hoiCleanup();
    form._hoiCleanup = null;
  }
  $("#congHoi").classList.add("is-off");
  // Bí mật (mật khẩu tạm) không được nằm lại trong DOM sau khi đóng hộp.
  if ($("#hoiKhoi")) $("#hoiKhoi").innerHTML = "";
  $("#hoiNut").disabled = false;
  const tra = hoiDangMo;
  hoiDangMo = null;
  if (tra) tra(gia_tri);
}

$("#hoiform")?.addEventListener("input", (e) => {
  const can = e.currentTarget.dataset.goXacNhan;
  if (can && e.target.name === "_go_xac_nhan") {
    $("#hoiNut").disabled = e.target.value.trim() !== can;
  }
});
$("#hoiform")?.addEventListener("click", async (e) => {
  if (!e.target.closest("[data-hoi-chep]")) return;
  const ma = $("#hoiKhoi code");
  try {
    await navigator.clipboard.writeText(ma ? ma.textContent : "");
    toast("Đã chép.");
  } catch { toast("Trình duyệt không cho chép — bôi đen rồi chép tay.", true); }
});
$("#hoiform")?.addEventListener("submit", (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.currentTarget).entries());
  for (const k of Object.keys(d)) if (typeof d[k] === "string") d[k] = d[k].trim();
  const can = e.currentTarget.dataset.goXacNhan;
  if (can && d._go_xac_nhan !== can) {
    $("#hoiLoi").textContent = `Gõ đúng “${can}” để xác nhận.`;
    return;
  }
  delete d._go_xac_nhan;
  hoiDong(d);
});
$("#hoiHuy")?.addEventListener("click", (e) => { e.preventDefault(); hoiDong(null); });
$("#hoiDongBtn")?.addEventListener("click", () => hoiDong(null));
$("#hoiHuyBtn")?.addEventListener("click", () => hoiDong(null));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && hoiDangMo) hoiDong(null);
});

/* ---------------- nhật ký ---------------- */

/* Màn Nhật ký cũ (`loadEvents` gọi `/api/events`) đã được thay thế hoàn toàn
 * bằng mô-đun Nhật ký kiểm toán tại `27-nhat-ky.js` (`/api/nhat-ky`). */


/* Định dạng số và tiền tệ kiểu Việt Nam — màn Kho, Công việc và Phân tích dùng chung. */
const num = (n) => Number(n || 0).toLocaleString("vi-VN");
const vnd0 = (n) => Math.round(Number(n || 0)).toLocaleString("vi-VN") + "đ";

/* ---------------- dữ liệu cá nhân (Luật 91/2025, NĐ 356/2025) ---------------- */

// Xoá dữ liệu KHÔNG hoàn tác được. Nên luồng bắt buộc là: tra cứu để nhìn
// thấy sẽ mất gì -> gõ lại số điện thoại -> mới xoá được. Không có nút xoá
// nào bấm được bằng một cú lỡ tay.
async function loadPdpdPolicy() {
  const p = await api("/pdpd");
  $("#pdpdPolicy").innerHTML =
    `Hội thoại lưu tối đa <b>${p.thoi_han_ngay} ngày</b>`
    + ` · ${p.tu_dong_don ? "tự dọn hằng ngày" : "dọn thủ công"}`
    + ` · ${p.so_hoi_thoai_qua_han} hội thoại quá hạn`
    + `<br>Đơn hàng KHÔNG bị xoá theo thời hạn — chứng từ kế toán phải lưu`
    + ` tối thiểu 10 năm (Luật Kế toán 2015, Điều 41).`;
}

/* Khối xoá vẽ theo TRẠNG THÁI PHIẾU, không vẽ sẵn rồi để máy chủ từ chối.
 *
 * Máy chủ chặn xoá khi chưa có phiếu duyệt (409). Nếu giao diện vẫn hiện ô
 * nhập và nút Xoá đỏ chót thì cú bấm ấy chắc chắn thất bại — và một nút
 * "đôi khi không làm gì" dạy người vận hành rằng lỗi là chuyện bình thường,
 * đúng thói quen khiến người ta bấm qua cả những cảnh báo thật. */
function pdpdKhoiXoa(d) {
  const pd = d.phieu_duyet || {};
  /* Cả hệ thống chỉ có một người mang quyền `khach.xoa` thì phiếu nào cũng
     treo vĩnh viễn, vì người tạo không tự duyệt được. Không nói ra thì nó
     treo im lặng — dashboard chỉ hiện "chờ người khác duyệt" mãi mãi, trong
     khi thời hạn đáp ứng yêu cầu xoá là do luật đặt. */
  const ket = pd.so_nguoi_duyet_duoc < 2
    ? `<div class="kit__note kit__note--halt">⚠ Cả hệ thống chỉ có
        <b>${esc(String(pd.so_nguoi_duyet_duoc ?? 0))}</b> người dùng được quyền
        <code>khach.xoa</code>. Người tạo phiếu không tự duyệt được, nên phiếu sẽ
        <b>treo mãi</b> và yêu cầu xoá của khách không bao giờ được đáp ứng.
        Cấp quyền ấy cho ít nhất một người nữa ở <b>Nhân sự &amp; Phân quyền</b>.</div>`
    : "";
  if (pd.xoa_duoc) {
    return `<div class="kit__note">Đã có phiếu duyệt của người khác — phiếu này
        <b>dùng một lần</b>, xoá xong là hết hiệu lực.</div>
      <div class="danger__row">
        <input id="pdpdConfirm" placeholder="Gõ lại ${esc(d.so_dien_thoai)}" autocomplete="off">
        <input id="pdpdReason" placeholder="Lý do (khách yêu cầu qua Zalo…)" autocomplete="off">
        <button type="button" class="btn btn--sm btn--halt" id="pdpdDelete">Xoá dữ liệu</button>
      </div>`;
  }
  if (pd.co_phieu) {
    return ket + `<div class="kit__note">Đã có phiếu xin xoá, <b>đang chờ người khác duyệt</b>
      ở khối “Phiếu duyệt xoá” bên dưới. Người tạo phiếu không tự duyệt được —
      đó là chỗ con mắt thứ hai nằm.</div>`;
  }
  return ket + `<div class="kit__note">Xoá dữ liệu cá nhân cần <b>hai người</b>: xin phiếu ở đây,
      một người khác duyệt ở khối “Phiếu duyệt xoá” bên dưới.</div>
    <div class="danger__row">
      <button type="button" class="btn btn--sm" id="pdpdXinDuyet">Xin duyệt xoá</button>
    </div>`;
}

$("#pdpdform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const sdt = new FormData(e.target).get("sdt");
  $("#pdpdOut").innerHTML = "";
  let d;
  try { d = await api("/pdpd/" + encodeURIComponent(sdt)); }
  catch (err) { toast(err.message, true); return; }

  /* Máy chủ chỉ trả dữ liệu trong kênh người này được giao. Còn dữ liệu ở
     kênh khác thì PHẢI nói ra: im lặng là nhân viên trả lời khách "không
     giữ gì của anh/chị" trong khi kênh khác có — sai nghĩa vụ trả lời yêu
     cầu của chủ thể dữ liệu. */
  const ngoai = d.con_ngoai_pham_vi
    ? `<p class="kit__note"><b>Còn dữ liệu của số này ở kênh bạn không được giao.</b>
        Chuyển yêu cầu cho quản trị để xem và xử lý đủ.</p>` : "";
  if (!d.co_du_lieu) {
    $("#pdpdOut").innerHTML = ngoai ||
      `<p class="empty">Không tìm thấy dữ liệu nào của số ${esc(d.so_dien_thoai)}.</p>`;
    return;
  }

  const don = d.don_hang.map((o) => `
    <div class="row">
      <span class="row__flag row__flag--spend"></span>
      <span class="row__body">
        <span class="row__title">${esc(o.ma_don)} · ${esc(o.khach_ten)}</span>
        <span class="row__sub">${esc(o.khach_dia_chi)}</span>
      </span>
      <span class="row__side"><span class="row__num">${vnd(o.tong_tien)}</span>
        <span class="row__time">${clock(o.created_at)}</span></span>
    </div>`).join("");

  const hoi = d.hoi_thoai.map((h) => `
    <div class="row">
      <span class="row__flag row__flag--assist"></span>
      <span class="row__body">
        <span class="row__title">${esc(h.customer_name || "Khách")} ${srcBadge(h.channel)}</span>
        <span class="row__sub">${h.msg_count} tin nhắn</span>
      </span>
      <span class="row__side"><span class="row__time">${clock(h.updated_at)}</span></span>
    </div>`).join("");

  /* Hồ sơ CRM: nơi lưu bị bỏ quên lâu nhất. Không hiện ở đây thì người
     vận hành duyệt một lần xoá mà không biết ghi chú và nhãn cũng đi theo. */
  const hs = (d.ho_so_khach || []).map((h) => `
    <div class="row">
      <span class="row__flag row__flag--assist"></span>
      <span class="row__body">
        <span class="row__title">${esc(h.display_name || "Khách")}</span>
        <span class="row__sub">${h.danh_tinh} danh tính kênh · ${h.ghi_chu} ghi chú ·
          ${h.nhan} nhãn${(h.nhan_ten || []).length ? ` (${esc(h.nhan_ten.join(", "))})` : ""} · ${h.dong_y} dòng đồng ý${h.co_sdt ? " · có số điện thoại" : ""}${h.co_email ? " · có email" : ""}</span>
      </span>
    </div>`).join("");

  $("#pdpdOut").innerHTML = `${ngoai}
    <h3 class="subhead">Đơn hàng (${d.so_don_hang}) — sẽ được ẩn danh, không xoá</h3>
    <div class="rows">${don || '<p class="empty">Không có.</p>'}</div>
    <h3 class="subhead">Hội thoại (${d.so_hoi_thoai}) — sẽ bị xoá hẳn cùng mọi tin nhắn</h3>
    <div class="rows">${hoi || '<p class="empty">Không có.</p>'}</div>
    <h3 class="subhead">Hồ sơ khách (${d.so_ho_so || 0}) — ẩn danh; ghi chú, nhãn xoá hẳn;
      danh tính từng kênh thay bằng khoá ẩn danh</h3>
    <div class="rows">${hs || '<p class="empty">Không có.</p>'}</div>
    <div class="danger">
      <div class="danger__head">Thực hiện yêu cầu xoá — không hoàn tác được</div>
      <div class="kit__note">Đơn hàng giữ lại mã đơn, sản phẩm và số tiền cho sổ sách;
        tên, số điện thoại và địa chỉ bị thay bằng dấu ẩn danh. Hội thoại và tin nhắn
        xoá hẳn. Mọi lần xoá đều được ghi vào nhật ký kèm căn cứ pháp lý.</div>
      ${pdpdKhoiXoa(d)}
    </div>`;

  /* Xin phiếu duyệt. Nút này CHỈ hiện khi chưa có phiếu — có phiếu rồi mà
     vẫn cho bấm là mỗi cú bấm lỡ tay thành một phiếu treo, và người duyệt
     không biết phiếu nào mới là phiếu đang có hiệu lực. */
  $("#pdpdXinDuyet")?.addEventListener("click", async () => {
    const t = await hoiHop({
      tieu_de: "Xin duyệt xoá dữ liệu",
      phu: `Số ${d.so_dien_thoai}. Chưa xoá gì cả — một người KHÁC phải duyệt phiếu này `
        + "ở khối “Phiếu duyệt xoá” bên dưới. Lý do đi vào nhật ký kiểm toán.",
      truong: [{
        name: "ly_do", label: "Lý do", value: "Khách yêu cầu xoá dữ liệu",
        required: true, maxlength: 300
      }],
      nut: "Xin duyệt",
    });
    if (!t || !t.ly_do) return;
    try {
      const r = await api(`/pdpd/${encodeURIComponent(d.so_dien_thoai)}/xin-duyet`, {
        method: "POST", body: JSON.stringify({ ly_do: t.ly_do }),
      });
      toast(r.da_co_san ? "Số này đã có phiếu đang chờ duyệt."
        : "Đã tạo phiếu. Một người khác cần duyệt ở khối bên dưới.");
      loadRetention();
      $("#pdpdform").requestSubmit();     // vẽ lại khối xoá theo trạng thái mới
    } catch (err) { toast(err.message, true); }
  });

  $("#pdpdDelete")?.addEventListener("click", async () => {
    const btn = $("#pdpdDelete");
    btn.disabled = true;
    try {
      const r = await api(`/pdpd/${encodeURIComponent(d.so_dien_thoai)}/xoa`, {
        method: "POST",
        body: JSON.stringify({
          xac_nhan_sdt: $("#pdpdConfirm").value,
          ly_do: $("#pdpdReason").value || "khách yêu cầu",
        }),
      });
      $("#pdpdOut").innerHTML = `<p class="kit__note">${esc(r.ghi_chu)}</p>`;
      toast("Đã thực hiện yêu cầu xoá.");
      loadPdpdPolicy();
      if (typeof window.nkLamMoi === "function") window.nkLamMoi();
    } catch (err) {
      toast(err.message, true); btn.disabled = false;
    }
  });
});

function _xoaDuLieuNhayCam() {
  state.toiId = null;
  state.toiQuyen = null;
  state.openConv = null;
  state.openContact = null;
  state.convDangMo = null;
  state.mobileViewingChat = false;
  if (state.timer) { clearInterval(state.timer); state.timer = null; }
  if (state.stream) { state.stream.close(); state.stream = null; }
  if (typeof dhState !== "undefined") { dhState.openId = null; dhState.detail = null; }
  if (typeof cvx !== "undefined") { cvx.moId = null; cvx.chiTiet = null; }
  ["#convlist", "#convdetail", "#contactlist", "#contactdetail", "#orders", "#orderDetail",
    "#cvxDs", "#cvxCt", "#docs", "#events", "#chuongDs"].forEach((sel) => {
      const el = $(sel);
      if (el) el.innerHTML = "";
    });
}

/* ---------------- cổng đăng nhập ---------------- */

// Dashboard đọc PII khách hàng và gửi tin nhân danh doanh nghiệp. Không
// vẽ gì cho tới khi biết chắc có phiên hợp lệ.
async function kiemPhien() {
  try {
    const nguoi = await api("/toi");
    // Bộ lọc "Khách của tôi" so `owner_user_id` với id này. Không nhớ lại
    // đây thì bộ lọc ấy luôn rỗng — và rỗng trông hệt như "chưa ai giao
    // khách cho bạn", nên không ai nhận ra là nó hỏng.
    state.toiId = nguoi.id;
    state.toiQuyen = new Set(nguoi.quyen || []);
    // Quản trị vừa đặt mật khẩu tạm (0068): máy chủ chặn mọi màn tới khi đổi.
    // Không dựng dashboard — chỉ hộp đặt mật khẩu mới (24c-nhan-su-vai-tro.js).
    if (nguoi.phai_doi_mat_khau) { nsvBatDoiMatKhau(); return false; }
    $("#cong").classList.add("is-off");
    const nhan = $("#rail-nguoi");
    if (nhan) nhan.innerHTML =
      `${esc(nguoi.ho_ten || nguoi.ten_dang_nhap)}`
      + ` · <a href="#" id="doimk" style="color:inherit">đổi mật khẩu</a>`
      + ` · <a href="#" id="haibuoc" style="color:inherit">bảo mật 2 bước</a>`
      + ` · <a href="#" id="logout" style="color:inherit">thoát</a>`;
    const doi = $("#doimk");
    if (doi) doi.addEventListener("click", (e) => {
      e.preventDefault();
      $("#mkerr").textContent = "";
      $("#congMk").classList.remove("is-off");
      $("#mkform").mat_khau_cu.focus();
    });
    const out = $("#logout");
    if (out) out.addEventListener("click", async (e) => {
      e.preventDefault();
      try { await api("/dang-xuat", { method: "POST" }); } catch { /* vẫn dọn phiên client */ }
      _xoaDuLieuNhayCam();
      if (typeof _tatLichSuKhiDangXuat === "function") _tatLichSuKhiDangXuat();
      location.replace(location.pathname + location.search);
    });
    return true;
  } catch {
    _xoaDuLieuNhayCam();
    $("#cong").classList.remove("is-off");
    return false;
  }
}

$("#mkhuy")?.addEventListener("click", async (e) => {
  e.preventDefault();
  if ($("#mkform").dataset.batBuoc) {         // bị bắt đổi: lối ra là đăng xuất
    await api("/dang-xuat", { method: "POST" });
    location.reload();
    return;
  }
  $("#mkform").reset();
  $("#congMk").classList.add("is-off");
});

/*
 * Đổi mật khẩu của chính mình.
 *
 * Ô "gõ lại" kiểm ở đây chứ không gửi lên máy chủ: gõ nhầm mật khẩu mới
 * rồi bị đá ra khỏi mọi thiết bị là một tình huống không lối thoát cho
 * người không phải quản trị — họ không tự mở lại được.
 *
 * Đổi xong máy chủ xoá mọi phiên, kể cả phiên đang dùng. Nên tải lại trang
 * để về màn đăng nhập, thay vì để người dùng bấm tiếp rồi gặp 401 ở một
 * thao tác ngẫu nhiên nào đó và tưởng hệ thống hỏng.
 *
 * Gửi kèm mật khẩu HIỆN TẠI: máy chủ đòi, để phiên bị chiếm không tự đổi
 * được mật khẩu rồi đá chủ thật ra khỏi mọi thiết bị.
 */
$("#mkform")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.currentTarget;
  const d = Object.fromEntries(new FormData(f).entries());
  if (d.mat_khau_moi !== d.nhac_lai) {
    $("#mkerr").textContent = "Hai ô không giống nhau.";
    return;
  }
  const nut = f.querySelector("button[type=submit]");
  nut.disabled = true;
  try {
    await api("/toi/doi-mat-khau", {
      method: "POST",
      body: JSON.stringify({ mat_khau_cu: d.mat_khau_cu, mat_khau_moi: d.mat_khau_moi }),
    });
    // Không alert(): hộp của trình duyệt chặn cả trang và trông như lỗi.
    // Toast rồi tải lại sau một nhịp — đủ để đọc, không đủ để bấm tiếp.
    toast("Đã đổi mật khẩu. Đăng nhập lại bằng mật khẩu mới.");
    setTimeout(() => location.reload(), 1400);
  } catch (err) {
    $("#mkerr").textContent = err.message;
    nut.disabled = false;
  }
});

$("#loginform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  const btn = e.target.querySelector('button[type="submit"]');
  btn.disabled = true;
  $("#loginerr").textContent = "";
  try {
    await api("/dang-nhap", { method: "POST", body: JSON.stringify(f) });
    location.reload();
  } catch (err) {
    // Thông báo giữ nguyên như máy chủ trả về — không tách "sai tên" khỏi
    // "sai mật khẩu", vì tách ra là chỉ cho người dò biết tên nào có thật.
    $("#loginerr").textContent = err.message || "Đăng nhập không thành công";
    // Mật khẩu đúng, tài khoản bật 2FA: hiện ô mã và giữ nguyên chữ đã gõ.
    if (err.chi_tiet && err.chi_tiet.can_ma_2fa) {
      $("#loginMa").hidden = false;
      e.target.ma_2fa.focus();
    }
    btn.disabled = false;
  }
});

/* ---------------- tầm nhìn khách của người khác ---------------- */

async function loadTamNhin() {
  const d = await api("/tam-nhin-khach");
  /* Mỗi mức hiện kèm HỆ QUẢ, không chỉ tên.
   *
   * Một ô chọn bốn giá trị mà không giải thích thì người ta chọn bừa rồi
   * không hiểu vì sao nhân viên kêu mất khách — và người bị gọi đầu tiên
   * là người vừa triển khai. */
  $("#tamnhin").innerHTML = d.cac_muc.map((m) => `
    <label class="row tamnhin__o">
      <span class="row__flag row__flag--${m.ma === d.muc ? "auto" : "assist"}"></span>
      <span class="row__main">
        <b><input type="radio" name="tamnhin" value="${esc(m.ma)}"${m.ma === d.muc ? " checked" : ""}> ${esc(m.nhan)}${m.ma === d.mac_dinh ? ' <span class="pill">mặc định</span>' : ""}</b>
        <span class="row__sub">${esc(m.he_qua)}</span>
      </span>
    </label>`).join("");
}

$("#tamnhin")?.addEventListener("change", async (e) => {
  const o = e.target.closest('input[name="tamnhin"]');
  if (!o) return;
  try {
    await api("/tam-nhin-khach", {
      method: "PUT", body: JSON.stringify({ muc: o.value }),
    });
    toast("Đã đổi. Áp dụng từ lần tải màn Khách hàng kế tiếp.");
    await loadTamNhin();
  } catch (err) { toast(err.message, true); await loadTamNhin(); }
});

/* ---------------- công việc ---------------- */

const congViec = { trangThai: [], uuTien: [], ds: [], banNhap: {} };
let cvKetQuaDangGui = false;
let cvKetQuaBangChung = null;

const CV_LOAI_DON = { sua: "Sửa đơn", huy: "Hủy đơn" };
const CV_KET_QUA = {
  thanh_cong: "Đã xử lý thành công",
  khong_the: "Không thể thực hiện",
  cho_doi_soat: "Đang chờ đối soát",
};

function cvLaXuLyDon(v) {
  return Boolean(v.order_id && CV_LOAI_DON[v.loai_xu_ly_don]);
}

function cvDuocXacNhan() {
  return state.toiQuyen.has("don.sua")
    && state.toiQuyen.has("cong_viec.sua");
}

function cvCoTrangThai(v) {
  /* Cờ màu theo TÌNH TRẠNG THẬT, không theo trạng thái danh nghĩa.
     Một việc "đang làm" nhưng đã quá hạn ba ngày thì không phải màu xanh. */
  if (v.qua_han) return "halt";
  if (v.trang_thai === "xong") return "auto";
  if (v.trang_thai === "huy") return "assist";
  return v.uu_tien === "gap" || v.uu_tien === "cao" ? "assist" : "auto";
}

function cvDong(v, nhanTT, nhanUT) {
  const chu = v.nguoi_nhan_ten
    ? `<span class="pill">${esc(v.nguoi_nhan_ten)}</span>`
    : '<span class="pill pill--warn">chưa giao</span>';
  const han = v.han
    ? `<span class="pill${v.qua_han ? " pill--warn" : ""}">${v.qua_han ? "quá hạn " : "hạn "}${hanDoc(v.han)}</span>`
    : "";
  const xuLyDon = cvLaXuLyDon(v);
  const loai = xuLyDon
    ? ` <span class="pill">${esc(CV_LOAI_DON[v.loai_xu_ly_don])}</span>` : "";
  const don = v.ma_don ? ` · đơn ${esc(v.ma_don)}` : "";
  const ketQua = v.ket_qua_xu_ly_don
    ? ` · ${esc(CV_KET_QUA[v.ket_qua_xu_ly_don] || v.ket_qua_xu_ly_don)}` : "";
  const xacNhan = xuLyDon && cvDuocXacNhan()
    && !["thanh_cong", "khong_the"].includes(v.ket_qua_xu_ly_don);
  return `<div class="row" data-cv="${esc(v.id)}">
    <span class="row__flag row__flag--${cvCoTrangThai(v)}"></span>
    <div class="row__main">
      <b>${esc(v.tieu_de)}${loai}${v.nguon === "agent"
      ? ' <span class="pill">agent chuyển</span>' : ""}</b>
      <span class="row__sub">${esc(nhanTT[v.trang_thai] || v.trang_thai)} · ${esc(nhanUT[v.uu_tien] || v.uu_tien)}${don}${ketQua}${v.khach_ten ? " · " + esc(v.khach_ten) : ""}${v.mo_ta ? " · " + esc(v.mo_ta.slice(0, 90)) : ""} · tạo ${clock(v.tao_luc)}</span>
    </div>
    <div class="row__side">
      <span>${chu} ${han}</span>
      <span class="row__nut">
        ${!xuLyDon && v.trang_thai !== "xong"
      ? `<button type="button" class="btn btn--sm btn--ghost" data-cvxong="${esc(v.id)}">Xong</button>`
      : !xuLyDon
        ? `<button type="button" class="btn btn--sm btn--ghost" data-cvmolai="${esc(v.id)}">Mở lại</button>`
        : ""}
        ${xuLyDon ? `<button type="button" class="btn btn--sm btn--ghost" data-cvchitiet="${esc(v.id)}">Chi tiết</button>` : ""}
        ${xacNhan ? `<button type="button" class="btn btn--sm" data-cvketqua="${esc(v.id)}">Xác nhận</button>` : ""}
        <button type="button" class="btn btn--sm btn--ghost" data-cvnhan="${esc(v.id)}">Nhận</button>
        <button type="button" class="btn btn--sm btn--ghost" data-cvsua="${esc(v.id)}">Sửa</button>
      </span>
    </div>
  </div>`;
}

function cvLuuBanNhap() {
  const id = congViec.dangXem;
  if (!id || !$("#cvkKetQua") || !$("#cvkLyDo")) return;
  congViec.banNhap[id] = {
    ket_qua: $("#cvkKetQua").value,
    ly_do: $("#cvkLyDo").value,
  };
}

function cvDongKetQua() {
  cvLuuBanNhap();
  $("#congCvKetQua").classList.add("is-off");
}

function cvLoiTheoMa(err) {
  const nhan = {
    403: "Bạn không có quyền xác nhận công việc này.",
    404: "Công việc hoặc đơn hàng không còn tồn tại.",
    409: "Trạng thái hoặc bằng chứng ERPNext không phù hợp.",
    422: "Dữ liệu xác nhận chưa hợp lệ.",
  };
  return `${nhan[err.ma] || "Không gửi được kết quả."} ${err.message || ""}`.trim();
}

async function cvApiCoHan(path, options = {}, ms = 15000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  try {
    return await api(path, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

function cvVeBangChung(v, data = null, loi = "") {
  const el = $("#cvkBangChung");
  el.classList.toggle("cvk__evidence--error", Boolean(loi));
  el.classList.toggle("cvk__evidence--pending", !data && !loi);
  if (loi) {
    el.textContent = loi;
  } else if (!data) {
    el.textContent = "Đang đọc trạng thái hiện hành từ ERPNext…";
  } else {
    el.innerHTML = `<b>ERPNext ${esc(data.erp_tham_chieu)}</b> · ${esc(data.trang_thai || "chưa có trạng thái")} · docstatus ${esc(data.docstatus)}<br>Phiên bản xác minh: ${esc(data.modified || "không có")}`;
  }
  $("#cvkDocLai").hidden = !cvDuocXacNhan() || !cvLaXuLyDon(v);
}

async function cvTaiBangChung(v) {
  cvKetQuaBangChung = null;
  cvVeBangChung(v);
  try {
    const path = `/orders/${encodeURIComponent(v.order_id)}/action-evidence?cong_viec_id=${encodeURIComponent(v.id)}`;
    cvKetQuaBangChung = await cvApiCoHan(path, {}, 15000);
    cvVeBangChung(v, cvKetQuaBangChung);
  } catch (err) {
    const msg = err.name === "AbortError"
      ? "ERPNext phản hồi quá lâu. Công việc chưa thay đổi; thử đọc lại sau."
      : cvLoiTheoMa(err);
    cvVeBangChung(v, null, msg);
  }
}

async function cvMoKetQua(id, moThaoTac = false) {
  const v = (congViec.ds || []).find((x) => x.id === id);
  if (!v || !cvLaXuLyDon(v)) return;
  cvLuuBanNhap();
  congViec.dangXem = id;
  cvKetQuaBangChung = null;
  const nhap = congViec.banNhap[id] || {
    ket_qua: v.ket_qua_xu_ly_don || "thanh_cong",
    ly_do: v.ly_do_ket_qua || "",
  };
  $("#cvkTen").textContent = v.tieu_de;
  $("#cvkPhu").textContent = `${CV_LOAI_DON[v.loai_xu_ly_don]} · đơn ${v.ma_don || "—"}`;
  $("#cvkChiTiet").innerHTML = [
    ["Trạng thái", v.trang_thai],
    ["Ưu tiên", v.uu_tien],
    ["Người phụ trách", v.nguoi_nhan_ten || "Chưa giao"],
    ["Tạo lúc", new Date(v.tao_luc).toLocaleString("vi-VN")],
    ["Mã ERP", v.order_erp_ma_don || "Chưa đồng bộ"],
    ["Trạng thái đơn", v.order_trang_thai || "—"],
    ["Xử lý bởi", v.xu_ly_boi_ten || "Chưa xác nhận"],
    ["Trạng thái ERP đã lưu", v.erp_trang_thai || "Chưa có"],
    ["Yêu cầu khách hàng", v.mo_ta || "Không có mô tả"],
    ["Kết quả đã lưu", v.ket_qua_xu_ly_don
      ? `${CV_KET_QUA[v.ket_qua_xu_ly_don] || v.ket_qua_xu_ly_don}${v.ly_do_ket_qua ? " — " + v.ly_do_ket_qua : ""}` : "Chưa có"],
  ].map(([label, value], i) => `<div class="cvk__item${i >= 8 ? " cvk__item--wide" : ""}">
      <span class="cvk__label">${esc(label)}</span><span class="cvk__value">${esc(value)}</span>
    </div>`).join("");
  $("#cvkKetQua").value = nhap.ket_qua;
  $("#cvkLyDo").value = nhap.ly_do;
  $("#cvkLoi").textContent = "";
  $("#cvkHoiThoai").hidden = !v.conversation_id;
  const duocLam = moThaoTac && cvDuocXacNhan()
    && !["thanh_cong", "khong_the"].includes(v.ket_qua_xu_ly_don);
  $("#cvkThaoTac").hidden = !duocLam;
  $("#cvkGui").hidden = !duocLam;
  $("#cvkDocLai").hidden = !duocLam;
  $("#congCvKetQua").classList.remove("is-off");
  if (duocLam) await cvTaiBangChung(v);
  else cvVeBangChung(v, v.erp_tham_chieu ? {
    erp_tham_chieu: v.erp_tham_chieu,
    trang_thai: v.erp_trang_thai,
    modified: v.erp_sua_luc,
    docstatus: "—",
  } : null, v.erp_tham_chieu ? "" : "Chưa có bằng chứng ERPNext đã lưu.");
}

async function cvGuiKetQua(e) {
  e.preventDefault();
  if (cvKetQuaDangGui) return;
  const v = (congViec.ds || []).find((x) => x.id === congViec.dangXem);
  if (!v || !cvDuocXacNhan()) return;
  const d = Object.fromEntries(new FormData(e.currentTarget).entries());
  const bangChungSua = cvKetQuaBangChung
    ? cvKetQuaBangChung.modified || null : null;
  if (d.ket_qua === "thanh_cong"
    && v.loai_xu_ly_don === "sua" && !bangChungSua) {
    $("#cvkLoi").textContent =
      "Yêu cầu sửa thành công chưa có phiên bản ERPNext đã xác minh. Bấm “Đọc lại ERPNext”.";
    return;
  }
  if (d.ket_qua === "khong_the" && String(d.ly_do || "").trim().length < 3) {
    $("#cvkLoi").textContent = "Kết quả không thể thực hiện cần có lý do rõ ràng.";
    return;
  }
  cvKetQuaDangGui = true;
  const cvkGui = $("#cvkGui");
  cvkGui.disabled = true;
  cvkGui.textContent = "Đang xác nhận…";
  $("#cvkLoi").textContent = "";
  try {
    const result = await cvApiCoHan(
      `/orders/${encodeURIComponent(v.order_id)}/confirm-action-result`,
      {
        method: "POST",
        body: JSON.stringify({
          cong_viec_id: v.id,
          loai: v.loai_xu_ly_don,
          ket_qua: d.ket_qua,
          ly_do: d.ly_do || "",
          erp_modified_at: bangChungSua,
        }),
      },
      20000,
    );
    delete congViec.banNhap[v.id];
    const cho = result.ket_qua === "cho_doi_soat";
    toast(result.thong_bao || (cho ? "Đang chờ đối soát." : "Đã ghi nhận kết quả."), cho);
    await loadCongViec();
    const moi = congViec.ds.find((x) => x.id === v.id);
    if (moi) {
      moi.trang_thai = result.trang_thai_cong_viec;
      moi.ket_qua_xu_ly_don = result.ket_qua;
    }
    cvDongKetQua();
  } catch (err) {
    $("#cvkLoi").textContent = err.name === "AbortError"
      ? "Yêu cầu bị Timeout; không đổi trạng thái công việc trên giao diện. Tải lại danh sách trước khi thử lại."
      : cvLoiTheoMa(err);
  } finally {
    cvKetQuaDangGui = false;
    cvkGui.disabled = false;
    cvkGui.textContent = "Xác nhận kết quả";
  }
}

$("#cvkForm")?.addEventListener("submit", cvGuiKetQua);
$("#cvkDong")?.addEventListener("click", (e) => { e.preventDefault(); cvDongKetQua(); });
$("#cvkDocLai")?.addEventListener("click", async () => {
  const v = congViec.ds.find((x) => x.id === congViec.dangXem);
  if (v && !cvKetQuaDangGui) await cvTaiBangChung(v);
});
$("#cvkHoiThoai")?.addEventListener("click", () => {
  const v = congViec.ds.find((x) => x.id === congViec.dangXem);
  if (!v?.conversation_id) return;
  cvDongKetQua();
  state.openConv = v.conversation_id;
  doiMan("hoithoai");
});

/* GIAO VIỆC, ĐỔI ƯU TIÊN, ĐỔI HẠN, HUỶ — bốn việc API đã làm được từ lâu
 * mà màn hình không có đường nào gọi tới.
 *
 * Hệ quả đo được 15.09.2026: quyền `cong_viec.giao` nằm trong danh mục,
 * cấp được cho vai trò, nhưng KHÔNG cách nào dùng — người trực chỉ tự nhận
 * việc về mình được, không đẩy sang đồng nghiệp được. Trưởng ca muốn phân
 * việc thì phải gọi điện bảo nhau, và màn Công việc thành một danh sách
 * chỉ để đọc. Cùng lớp lỗi với `manager` kênh ở màn Nhân sự: quyền có,
 * cửa không.
 *
 * Một nút "Sửa" mở một hộp cho cả bốn, thay vì bốn nút trên mỗi dòng —
 * dòng việc đã có ba nút rồi, thêm bốn nữa là không ai tìm thấy gì.
 */
async function cvMoSua(id) {
  const v = (congViec.ds || []).find((x) => x.id === id);
  if (!v) return;
  const giaoDuoc = state.toiQuyen.has("cong_viec.giao");

  /* Danh sách người chỉ tải khi CÓ quyền giao và CÓ quyền đọc người dùng.
     Thiếu quyền đọc mà vẫn gọi là một toast lỗi đỏ mỗi lần bấm Sửa. */
  let nguoiChon = null;
  if (giaoDuoc && state.toiQuyen.has("nguoi_dung.doc")) {
    try {
      const ds = (await api("/nguoi-dung")).nguoi_dung || [];
      nguoiChon = [{ value: "", label: "— chưa giao cho ai —" }].concat(
        ds.filter((n) => !n.khoa).map((n) => ({
          value: n.id, label: n.ho_ten || n.ten_dang_nhap
        })));
    } catch { nguoiChon = null; }
  }

  const truong = [
    {
      name: "uu_tien", label: "Mức ưu tiên", type: "select",
      value: v.uu_tien,
      options: congViec.uuTien.map((u) => ({ value: u.ma, label: u.nhan }))
    },
    {
      name: "han", label: "Hạn", type: "date",
      hint: "để trống là bỏ hạn",
      value: v.han ? String(v.han).slice(0, 10) : ""
    },
  ];
  if (!cvLaXuLyDon(v)) {
    truong.push({
      name: "trang_thai", label: "Trạng thái", type: "select",
      value: v.trang_thai,
      options: congViec.trangThai.map((t) => ({ value: t.ma, label: t.nhan }))
    });
  }
  if (nguoiChon) {
    truong.splice(2, 0, {
      name: "nguoi_nhan", label: "Người phụ trách",
      type: "select", value: v.nguoi_nhan || "",
      options: nguoiChon
    });
  }

  const d = await hoiHop({
    tieu_de: v.tieu_de,
    phu: giaoDuoc ? "" : "Bạn không có quyền giao việc cho người khác — "
      + "đổi được ưu tiên, hạn và trạng thái.",
    truong, nut: "Lưu",
  });
  if (!d) return;

  const than = { uu_tien: d.uu_tien };
  if (d.trang_thai) than.trang_thai = d.trang_thai;
  // Phân biệt "không gửi" với "gửi rỗng": máy chủ cần cờ riêng mới xoá được
  // hạn và thu hồi được người nhận (xem SuaIn trong agent/api/cong_viec.py).
  if (d.han) than.han = new Date(d.han + "T23:59:59").toISOString();
  else than.xoa_han = true;
  if (nguoiChon) {
    if (d.nguoi_nhan) than.nguoi_nhan = d.nguoi_nhan;
    else than.xoa_nguoi_nhan = true;
  }
  try {
    await api(`/cong-viec/${id}`, { method: "PUT", body: JSON.stringify(than) });
    toast("Đã lưu việc.");
    await loadCongViec();
  } catch (e) { toast(e.message, true); }
}

async function loadCongViec() {
  const q = new URLSearchParams();
  if (state.cvTrangThai) q.set("trang_thai", state.cvTrangThai);
  if (state.cvCuaToi) q.set("cua_toi", "true");
  const d = await api(`/cong-viec?${q}`);
  congViec.trangThai = d.trang_thai;
  congViec.uuTien = d.uu_tien;
  congViec.ds = d.cong_viec;
  const nhanTT = Object.fromEntries(d.trang_thai.map((t) => [t.ma, t.nhan]));
  const nhanUT = Object.fromEntries(d.uu_tien.map((t) => [t.ma, t.nhan]));

  /* Chỉ số trên thanh điều hướng đếm việc CHƯA XONG, không đếm tổng.
     Tổng thì chỉ tăng, và một con số chỉ tăng là con số không ai nhìn. */
  const chuaXong = d.cong_viec.filter(
    (v) => v.trang_thai === "moi" || v.trang_thai === "dang_lam").length;
  if (typeof dongBoDemCongViec === "function") dongBoDemCongViec(chuaXong);
  else $("#c-congviec").textContent = chuaXong || "";
  $("#cv-ds").innerHTML = d.cong_viec.length
    ? d.cong_viec.map((v) => cvDong(v, nhanTT, nhanUT)).join("")
    : '<p class="empty">Không có việc nào trong bộ lọc này.</p>';
  // Màn Công việc mới (25-cong-viec.js) nghe để vẽ lại sau khi hộp xác nhận
  // kết quả đơn ở đây vừa đổi dữ liệu.
  document.dispatchEvent(new CustomEvent("congviec:doi"));
}

$("#cv-loc")?.addEventListener("click", (e) => {
  const chip = e.target.closest("[data-cvloc], [data-cvtoi]");
  if (!chip) return;
  if (chip.dataset.cvtoi) {
    state.cvCuaToi = !state.cvCuaToi;
    chip.classList.toggle("is-on", state.cvCuaToi);
  } else {
    state.cvTrangThai = chip.dataset.cvloc;
    $$("#cv-loc [data-cvloc]").forEach((c) => c.classList.toggle("is-on", c === chip));
  }
  loadCongViec();
});

$("#cv-them")?.addEventListener("click", async () => {
  if (typeof cvxTaoViec === "function") {
    cvxTaoViec();
    return;
  }
  const d = await hoiHop({
    tieu_de: "Việc mới",
    truong: [
      {
        name: "tieu_de", label: "Việc cần làm", required: true, maxlength: 200,
        placeholder: "Gọi lại chị Hoa xác nhận đơn"
      },
      { name: "han", label: "Hạn", type: "date", hint: "để trống nếu không có" },
    ],
    nut: "Thêm việc",
  });
  if (!d || !d.tieu_de) return;
  try {
    await api("/cong-viec", {
      method: "POST",
      body: JSON.stringify({
        tieu_de: d.tieu_de,
        // Hạn "ngày X" nghĩa là hết ngày X theo giờ máy người dùng, không
        // phải 0h UTC (= 7h sáng VN): việc hạn hôm nay mà báo quá hạn từ
        // sáng là báo sai.
        han: d.han ? new Date(d.han + "T23:59:59").toISOString() : null,
      }),
    });
    toast("Đã thêm việc.");
    await loadCongViec();
  } catch (e) { toast(e.message, true); }
});

$("#cv-ds")?.addEventListener("click", async (e) => {
  const ketqua = e.target.closest("[data-cvketqua]");
  if (ketqua) { await cvMoKetQua(ketqua.dataset.cvketqua, true); return; }
  const chitiet = e.target.closest("[data-cvchitiet]");
  if (chitiet) { await cvMoKetQua(chitiet.dataset.cvchitiet, false); return; }
  const sua = e.target.closest("[data-cvsua]");
  if (sua) { await cvMoSua(sua.dataset.cvsua); return; }
  const xong = e.target.closest("[data-cvxong]");
  const molai = e.target.closest("[data-cvmolai]");
  const nhan = e.target.closest("[data-cvnhan]");
  const than = xong ? { trang_thai: "xong" }
    : molai ? { trang_thai: "dang_lam" }
      : nhan ? { nguoi_nhan: state.toiId, trang_thai: "dang_lam" } : null;
  if (!than) return;
  const id = (xong || molai || nhan).dataset.cvxong
    || (xong || molai || nhan).dataset.cvmolai
    || (xong || molai || nhan).dataset.cvnhan;
  try {
    await api(`/cong-viec/${id}`, { method: "PUT", body: JSON.stringify(than) });
    toast(xong ? "Đã đánh dấu xong." : molai ? "Đã mở lại." : "Bạn đã nhận việc này.");
    await loadCongViec();
  } catch (err) { toast(err.message, true); }
});

/* ---------------- hồ sơ agent ---------------- */

const hoSoAgent = { ds: [], toanCuc: null };

async function loadHoSoAgent() {
  const d = await api("/ho-so-agent");
  hoSoAgent.ds = d.ho_so;
  hoSoAgent.toanCuc = d.toan_cuc;
  $("#hsa-toancuc").textContent =
    `toàn cục: ngưỡng ${d.toan_cuc.nguong_tu_tin} · trần ${usd(d.toan_cuc.tran_chi_phi)}`;

  $("#hsa-ds").innerHTML = d.ho_so.length ? d.ho_so.map((h) => {
    /* Hiện cả giá trị ĐÃ LƯU lẫn giá trị CÓ HIỆU LỰC khi chúng khác nhau.
     *
     * Chỉ hiện giá trị đã lưu là màn hình nói dối: người dùng gõ 0.3, màn
     * hình hiện 0.3, hệ thống chạy bằng 0.55, và không gì nói cho họ biết
     * vì sao agent vẫn chuyển người sớm như trước. */
    const bi_siet = (h.nguong_tu_tin !== null && h.nguong_tu_tin !== h.nguong_hieu_luc)
      || (h.tran_chi_phi !== null && h.tran_chi_phi !== h.tran_hieu_luc);
    return `<div class="row">
      <span class="row__flag row__flag--${h.bat ? "auto" : "assist"}"></span>
      <div class="row__main">
        <b>${esc(h.ten)}${h.bat ? "" : ' <span class="pill">đang tắt</span>'}${bi_siet ? ' <span class="pill pill--warn">đã siết về ngưỡng toàn cục</span>' : ""}</b>
        <span class="row__sub">${esc(h.mo_ta || "—")}${h.huong_dan ? " · có hướng dẫn riêng" : ""}</span>
      </div>
      <div class="row__side">
        <span><span class="pill">ngưỡng ${h.nguong_hieu_luc}</span>
          <span class="pill">trần ${usd(h.tran_hieu_luc)}</span>
          <span class="pill">${h.so_kenh} kênh</span></span>
        <span class="row__nut">
          <button type="button" class="btn btn--sm btn--ghost" data-hsasua="${esc(h.id)}">Sửa</button>
          <button type="button" class="btn btn--sm btn--ghost" data-hsaxoa="${esc(h.id)}">Xoá</button>
        </span>
      </div>
    </div>`;
  }).join("")
    : '<p class="empty">Chưa có hồ sơ nào. Mọi kênh đang chạy bằng cấu hình mặc định.</p>';
}

/* Form thay cho năm hộp prompt() nối nhau — hướng dẫn 4000 ký tự không
 * viết được trong một ô một dòng, và bấm Huỷ ở hộp thứ tư là mất sạch ba
 * hộp trước. Form là phần tử tĩnh trong index.html, nên vòng làm mới 6 giây
 * dựng lại `#hsa-ds` không đụng tới thứ người ta đang gõ. */
function hsaMoForm(cu) {
  const f = $("#hsaForm");
  f.reset();
  f.ho_so_id.value = cu ? cu.id : "";
  f.ten.value = cu ? cu.ten : "";
  f.mo_ta.value = cu ? cu.mo_ta || "" : "";
  f.huong_dan.value = cu ? cu.huong_dan || "" : "";
  f.nguong_tu_tin.value = cu && cu.nguong_tu_tin !== null ? String(cu.nguong_tu_tin) : "";
  f.tran_chi_phi.value = cu && cu.tran_chi_phi !== null ? String(cu.tran_chi_phi) : "";
  f.bat.checked = cu ? !!cu.bat : true;
  $("#hsaGhiChu").textContent = `Toàn cục đang là ngưỡng ${hoSoAgent.toanCuc.nguong_tu_tin} · trần ${usd(hoSoAgent.toanCuc.tran_chi_phi)}. Ở đây chỉ siết thêm được: đặt lỏng hơn thì hệ thống vẫn chạy bằng toàn cục.`;
  f.classList.remove("is-hidden");
  f.ten.focus();
}

$("#hsa-them")?.addEventListener("click", () => hsaMoForm(null));
$("#hsaHuy")?.addEventListener("click", () => $("#hsaForm").classList.add("is-hidden"));

$("#hsaForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.currentTarget;
  const than = {
    ten: f.ten.value.trim(), mo_ta: f.mo_ta.value.trim(),
    huong_dan: f.huong_dan.value.trim(),
    nguong_tu_tin: f.nguong_tu_tin.value.trim() ? Number(f.nguong_tu_tin.value) : null,
    tran_chi_phi: f.tran_chi_phi.value.trim() ? Number(f.tran_chi_phi.value) : null,
    bat: f.bat.checked,
  };
  const nut = f.querySelector("button[type=submit]");
  nut.disabled = true;
  try {
    const d = f.ho_so_id.value
      ? await api(`/ho-so-agent/${f.ho_so_id.value}`, { method: "PUT", body: JSON.stringify(than) })
      : await api("/ho-so-agent", { method: "POST", body: JSON.stringify(than) });
    toast(d.nguong_hieu_luc !== d.nguong_tu_tin && d.nguong_tu_tin !== null
      ? `Đã lưu. Ngưỡng bị siết về ${d.nguong_hieu_luc} (mức toàn cục).`
      : "Đã lưu hồ sơ.");
    f.classList.add("is-hidden");
    await loadHoSoAgent();
  } catch (err) { toast(err.message, true); } finally { nut.disabled = false; }
});

$("#hsa-ds")?.addEventListener("click", async (e) => {
  const sua = e.target.closest("[data-hsasua]");
  if (sua) {
    hsaMoForm(hoSoAgent.ds.find((h) => h.id === sua.dataset.hsasua));
    $("#hsaForm").scrollIntoView({ behavior: "smooth", block: "nearest" });
    return;
  }
  const xoa = e.target.closest("[data-hsaxoa]");
  if (!xoa) return;
  const h = hoSoAgent.ds.find((x) => x.id === xoa.dataset.hsaxoa);
  /* Nói SỐ KÊNH bị ảnh hưởng và điều gì xảy ra với chúng — không hỏi "bạn
     có chắc không". Kênh không ngừng trả lời, chúng rơi về mặc định, và
     đó chính là thứ người bấm cần biết trước khi bấm. */
  if (!confirm(h.so_kenh
    ? `Xoá hồ sơ “${h.ten}”? ${h.so_kenh} kênh đang dùng sẽ quay về cấu hình mặc định — chúng KHÔNG ngừng trả lời.`
    : `Xoá hồ sơ “${h.ten}”? Chưa kênh nào dùng.`)) return;
  try {
    await api(`/ho-so-agent/${h.id}`, { method: "DELETE" });
    toast("Đã xoá hồ sơ.");
    await loadHoSoAgent();
  } catch (err) { toast(err.message, true); }
});

/* ---------------- trường thông tin khách tuỳ biến ---------------- */

const truongKhach = { ds: [], kieu: [] };

async function loadTruongKhach() {
  const doc = typeof coQuyen !== "function" || coQuyen("khach.doc");
  const sua = typeof coQuyen !== "function" || coQuyen("cau_hinh.sua");
  if ($("#truong-them")) $("#truong-them").hidden = !doc || !sua;
  if ($("#truongForm") && (!doc || !sua)) $("#truongForm").classList.add("is-hidden");
  if (!doc) {
    truongKhach.ds = [];
    if ($("#truong-dem")) $("#truong-dem").textContent = "";
    if ($("#truong-ds")) $("#truong-ds").innerHTML = '<p class="empty">Cần quyền <code>khach.doc</code> để xem trường khách.</p>';
    return;
  }
  const d = await api("/truong-khach");
  truongKhach.ds = d.truong;
  truongKhach.kieu = d.kieu;
  const nhanKieu = Object.fromEntries(d.kieu.map((k) => [k.ma, k.nhan]));
  $("#truong-dem").textContent = `${d.truong.length}/${d.toi_da} trường`;
  $("#truong-ds").innerHTML = d.truong.length ? d.truong.map((t) => `
    <div class="row"><span class="row__flag row__flag--${t.bat_buoc ? "assist" : "auto"}"></span>
      <div class="row__main"><b>${esc(t.nhan)}${t.bat_buoc ? ' <span class="pill pill--warn">bắt buộc</span>' : ""}</b>
        <span class="row__sub"><code>${esc(t.ma)}</code> · ${esc(nhanKieu[t.kieu] || t.kieu)}${(t.lua_chon || []).length ? " · " + t.lua_chon.map(esc).join(" / ") : ""}${t.hien_danh_sach ? " · hiện ở danh sách" : ""}</span></div>
      ${sua ? `<div class="row__side"><span class="row__nut"><button type="button" class="btn btn--sm btn--ghost" data-truongsua="${esc(t.ma)}">Sửa</button><button type="button" class="btn btn--sm btn--ghost" data-truongxoa="${esc(t.ma)}">Xoá</button></span></div>` : ""}
    </div>`).join("")
    : '<p class="empty">Chưa có trường nào. Bấm <b>Thêm trường</b> để hỏi khách thêm thông tin.</p>';
}

/* Form thay cho chuỗi prompt()/confirm(). Kiểu là ô CHỌN dựng từ danh mục
 * máy chủ trả về, nên không gõ sai được; khi sửa, mã và kiểu bị khoá đúng
 * như máy chủ từ chối (xem TruongSuaIn). */
function truongMoForm(t) {
  const f = $("#truongForm");
  f.reset();
  $("#truongKieu").innerHTML = truongKhach.kieu
    .map((k) => `<option value="${esc(k.ma)}">${esc(k.nhan)}</option>`).join("");
  f.ma.value = t ? t.ma : "";
  f.ma.disabled = !!t;
  f.nhan.value = t ? t.nhan : "";
  f.kieu.value = t ? t.kieu : (truongKhach.kieu[0] || {}).ma || "";
  f.kieu.disabled = !!t;
  f.lua_chon.value = t ? (t.lua_chon || []).join(", ") : "";
  f.goi_y.value = t ? t.goi_y || "" : "";
  f.thu_tu.value = t ? t.thu_tu : 100;
  f.bat_buoc.checked = t ? !!t.bat_buoc : false;
  f.hien_danh_sach.checked = t ? !!t.hien_danh_sach : false;
  f.dataset.sua = t ? t.ma : "";
  f.classList.remove("is-hidden");
  (t ? f.nhan : f.ma).focus();
}

$("#truong-them")?.addEventListener("click", () => truongMoForm(null));
$("#truongHuy")?.addEventListener("click", () => $("#truongForm").classList.add("is-hidden"));

$("#truongForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.currentTarget;
  const kieu = f.kieu.value;
  const lua_chon = (kieu === "chon" || kieu === "nhieu_chon")
    ? f.lua_chon.value.split(",").map((s) => s.trim()).filter(Boolean) : [];
  const chung = {
    nhan: f.nhan.value.trim(), goi_y: f.goi_y.value.trim(),
    bat_buoc: f.bat_buoc.checked, lua_chon,
    hien_danh_sach: f.hien_danh_sach.checked,
    thu_tu: Number(f.thu_tu.value) || 100,
  };
  const nut = f.querySelector("button[type=submit]");
  nut.disabled = true;
  try {
    if (f.dataset.sua) {
      await api(`/truong-khach/${f.dataset.sua}`, { method: "PUT", body: JSON.stringify(chung) });
      toast("Đã lưu trường.");
    } else {
      await api("/truong-khach", {
        method: "POST", body: JSON.stringify({ ma: f.ma.value.trim(), kieu, ...chung }),
      });
      toast("Đã thêm. Ô nhập hiện ngay trong hồ sơ mọi khách.");
    }
    f.classList.add("is-hidden");
    await loadTruongKhach();
  } catch (err) { toast(err.message, true); } finally { nut.disabled = false; }
});

$("#truong-ds")?.addEventListener("click", async (e) => {
  const sua = e.target.closest("[data-truongsua]");
  if (sua) {
    truongMoForm(truongKhach.ds.find((x) => x.ma === sua.dataset.truongsua));
    $("#truongForm").scrollIntoView({ behavior: "smooth", block: "nearest" });
    return;
  }

  const xoa = e.target.closest("[data-truongxoa]");
  if (!xoa) return;
  const ma = xoa.dataset.truongxoa;
  try {
    await api(`/truong-khach/${ma}`, { method: "DELETE" });
    toast("Đã xoá trường.");
    await loadTruongKhach();
  } catch (err) {
    /* Máy chủ trả 409 kèm SỐ hồ sơ sắp mất giá trị. Hỏi lại bằng đúng con
       số ấy, không hỏi "bạn có chắc không" — câu ấy không mang thông tin
       nào và người ta bấm OK theo phản xạ. */
    if (err.ma === 409 && confirm(`${err.message}\n\nXoá luôn các giá trị ấy?`)) {
      try {
        const d = await api(`/truong-khach/${ma}?xoa_ca_gia_tri=true`,
          { method: "DELETE" });
        toast(`Đã xoá trường và ${d.so_ho_so_da_xoa_gia_tri} giá trị.`);
        await loadTruongKhach();
      } catch (e2) { toast(e2.message, true); }
    } else if (err.ma !== 409) {
      toast(err.message, true);
    }
  }
});

/* ---------------- nhân sự: vai trò và quyền ---------------- */
/*
 * VÌ SAO MÀN NÀY HIỆN "QUYỀN THẬT" CHỨ KHÔNG CHỈ HIỆN VAI TRÒ
 *
 * Một người có thể mang nhiều vai trò, và vai trò `Quản trị` lấy quyền
 * thẳng từ mã chứ không từ CSDL. Nhìn danh sách vai trò thì không suy ra
 * được người ấy làm được gì — và khi có ai đó vào được màn lẽ ra không
 * được, câu hỏi đầu tiên luôn là "vì sao".
 *
 * `GET /api/nguoi-dung/{id}/quyen` trả lời đúng câu ấy: từng quyền, kèm
 * tên vai trò đã cấp nó.
 */

const nhanSu = { vaiTro: [], danhMuc: {}, dangSua: null };

function nsDongNguoi(n) {
  const vai = (n.vai_tro_ten || []).map((t) => `<span class="pill">${esc(t)}</span>`).join(" ")
    + (n.vai_tro_ngung || []).map((t) =>
      ` <span class="pill pill--warn" title="Vai trò đã ngừng dùng — không cấp quyền nào">${esc(t)} · ngừng dùng</span>`).join("")
    || '<span class="pill pill--warn">chưa có vai trò nào</span>';
  const coVai = (n.vai_tro_ten || []).length > 0;
  /* Số KÊNH người này được vào — trục lọc thứ hai, và là trục hay bị quên.
     Quản trị thấy mọi kênh nhờ quyền `*.xem_tat_ca`, nên với họ con số này
     không phải cảnh báo. Với người khác, 0 kênh = đăng nhập được mà không
     thấy hội thoại nào, khách nào — kể cả khách đã giao cho chính họ. */
  const laQuanTri = (n.vai_tro_ten || []).includes("Quản trị");
  const soKenh = Number(n.so_kenh || 0);
  const kenh = laQuanTri
    ? '<span class="pill">mọi kênh</span>'
    : `<span class="pill${soKenh ? "" : " pill--warn"}">${soKenh ? `${soKenh} kênh` : "chưa vào kênh nào"}</span>`;
  /* AI ĐỌC ĐƯỢC SỐ ĐIỆN THOẠI KHÁCH — con số quan trọng nhất của màn này về
     mặt bảo mật. Trước đây muốn biết phải tự đọc bảng trong CSDL, nên trên
     thực tế không ai biết. Quản trị thì hiển nhiên đọc được, không cần nhắc. */
  const soPii = Number(n.so_kenh_pii || 0);
  const pii = laQuanTri || !soPii ? ""
    : ` <span class="pill pill--warn" title="Trưởng nhóm của ${soPii} kênh: đọc được số điện thoại và email của khách trong những kênh ấy">đọc được SĐT · ${soPii} kênh</span>`;
  return `<div class="row" data-nguoi="${esc(n.id)}">
    <span class="row__flag row__flag--${n.khoa ? "halt" : coVai && (soKenh || laQuanTri) ? "auto" : "assist"}"></span>
    <div class="row__main">
      <b>${esc(n.ho_ten || n.ten_dang_nhap)}</b>
      <span class="row__sub">${esc(n.ten_dang_nhap)}${n.email ? " · " + esc(n.email) : ""}${n.khoa ? " · đã khoá" : ""}${
        n.dang_nhap_cuoi ? " · vào lần cuối " + clock(n.dang_nhap_cuoi) : " · chưa đăng nhập lần nào"}</span>
    </div>
    <div class="row__side">
      <span>${vai} ${kenh}${pii}</span>
      <span class="row__nut">
        <button type="button" class="btn btn--sm btn--ghost" data-xemquyen="${esc(n.id)}">Xem quyền</button>
        <button type="button" class="btn btn--sm btn--ghost" data-ganvai="${esc(n.id)}">Gán vai trò</button>
        <button type="button" class="btn btn--sm btn--ghost" data-gankenh="${esc(n.id)}">Kênh</button>
        <button type="button" class="btn btn--sm btn--ghost" data-khoa="${esc(n.ten_dang_nhap)}"
          data-dangkhoa="${n.khoa ? "1" : ""}">${n.khoa ? "Mở khoá" : "Khoá"}</button>
      </span>
    </div>
  </div>`;
}

function nsDongVaiTro(v) {
  /* Vai trò hệ thống hiện khoá và KHÔNG có nút xoá.
   *
   * Nút xoá bấm vào rồi báo 409 cũng "an toàn", nhưng nó dạy người dùng
   * rằng thông báo lỗi là chuyện bình thường — và lần sau họ bấm qua một
   * cảnh báo thật. */
  const soQuyen = v.toan_quyen
    ? "toàn bộ quyền (lấy từ mã)"
    : `${v.quyen.length} quyền`;
  /* Vai trò từng có người mang chỉ NGỪNG DÙNG được (mục 13.9) — Xoá chỉ
   * hiện khi máy chủ sẽ cho xoá (`xoa_duoc`). */
  const nut = (v.toan_quyen
    ? ""
    : `<button type="button" class="btn btn--sm btn--ghost" data-suavai="${esc(v.id)}">Sửa</button>`)
      + (v.he_thong ? "" : `<button type="button" class="btn btn--sm btn--ghost" data-trangthaivai="${esc(v.id)}">${v.dang_dung ? "Ngừng dùng" : "Dùng lại"}</button>`)
      + (v.xoa_duoc ? `<button type="button" class="btn btn--sm btn--ghost" data-xoavai="${esc(v.id)}">Xoá</button>` : "");
  return `<div class="row">
    <span class="row__flag row__flag--${v.toan_quyen ? "halt" : "auto"}"></span>
    <div class="row__main">
      <b>${esc(v.ten)}${v.he_thong ? ' <span class="pill">dựng sẵn</span>' : ""}${
        v.dang_dung === false ? ' <span class="tag tag--plain">ngừng dùng</span>' : ""}</b>
      <span class="row__sub">${esc(v.mo_ta || "—")}</span>
    </div>
    <div class="row__side">
      <span><span class="pill">${soQuyen}</span> <span class="pill">${v.so_nguoi} người</span></span>
      ${nut ? `<span class="row__nut">${nut}</span>` : ""}
    </div>
  </div>`;
}

async function loadNhanSu() {
  const [nguoi, vt, dm] = await Promise.all([
    api("/nguoi-dung"), api("/vai-tro"), api("/quyen"),
  ]);
  nhanSu.vaiTro = vt.vai_tro;
  nhanSu.danhMuc = dm.nhom;

  const ds = nguoi.nguoi_dung || nguoi.items || nguoi;
  // Dùng CHUNG với 24-nhan-su.js: bảng tick theo nhóm chức năng, khoá kèm
  // chuyển việc, lịch sử — một bản luật, không hai.
  nsv.nguoi = ds;
  nsv.vaiTro = vt.vai_tro;
  nsv.nhom = dm.nhom_hien_thi || [];
  nsv.nhayCam = dm.nhay_cam || {};
  nsvVeLichSu($("#nsLichSu"));
  /* Vòng làm mới 6 giây gọi lại hàm này. Dựng lại danh sách khi một bảng
     tick (vai trò, kênh) đang mở là XOÁ bảng ấy giữa lúc người ta đang tick
     — đo được trên hệ thống thật: bảng biến mất trước khi kịp bấm Lưu.
     Đang mở thì giữ nguyên danh sách; số đếm bên trên vẫn cập nhật. */
  const dangTick = $("#nsNguoi [data-vtbang], #nsNguoi [data-kenhbang]");
  if (!dangTick) {
    $("#nsNguoi").innerHTML = ds.length
      ? ds.map(nsDongNguoi).join("")
      : '<p class="empty">Chưa có nhân viên nào.</p>';
  }
  $("#nsVaiTro").innerHTML = nhanSu.vaiTro.map(nsDongVaiTro).join("");
  const chuaVai = ds.filter((n) => !(n.vai_tro_ten || []).length).length;
  $("#c-nhansu").textContent = chuaVai ? String(chuaVai) : "";
  $("#c-nhansu").title = chuaVai
    ? `${chuaVai} nhân viên chưa được cấp vai trò nào` : "";

  // TỔNG SỐ phải hiện ra. Huy hiệu trên thanh bên đếm số người CHƯA có vai
  // trò — một con số cảnh báo, không phải con số tồn kho. Người vận hành
  // hỏi "có bao nhiêu nhân viên" thì trước đây phải tự đếm bằng mắt.
  const dangLam = ds.filter((n) => !n.khoa).length;
  const daKhoa = ds.length - dangLam;
  $("#nsDem").textContent = [
    `${ds.length} tài khoản`,
    `${dangLam} đang làm`,
    daKhoa ? `${daKhoa} đã khoá` : "",
    chuaVai ? `${chuaVai} chưa có vai trò` : "",
  ].filter(Boolean).join(" · ");

  // Ô vai trò trong form thêm người: dựng lại mỗi lần tải để vai trò vừa
  // tạo xuất hiện ngay, không phải tải lại trang.
  const oVai = $("#nsVaiTroMoi");
  if (oVai) {
    oVai.innerHTML = '<option value="">— chưa gán, cấp sau —</option>'
      + nhanSu.vaiTro.filter((v) => v.dang_dung !== false)
        .map((v) => `<option value="${esc(v.id)}">${esc(v.ten)}</option>`).join("");
  }
}

/* Nhóm theo CHỨC NĂNG dashboard (phiếu việc mục 12.2) — dùng chung bảng
   của 24-nhan-su.js, không còn nhóm theo tiền tố mã quyền. */
function nsVeBangQuyen(dangCo) {
  return nsvBangQuyen(dangCo);
}

function nsMoSua(v) {
  nhanSu.dangSua = v;
  $("#nsSuaTieuDe").textContent = v ? `Sửa vai trò “${v.ten}”` : "Tạo vai trò mới";
  const f = $("#nsFormVaiTro");
  f.ten.value = v ? v.ten : "";
  f.mo_ta.value = v ? v.mo_ta : "";
  $("#nsQuyen").innerHTML = nsVeBangQuyen(v ? v.quyen : []);
  $("#nsPanelSua").hidden = false;
  $("#nsPanelSua").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

$("#nsThemVaiTro")?.addEventListener("click", () => nsMoSua(null));
$("#nsHuySua")?.addEventListener("click", () => { $("#nsPanelSua").hidden = true; });

$("#nsFormVaiTro")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const than = {
    ten: f.ten.value.trim(),
    mo_ta: f.mo_ta.value.trim(),
    quyen: $$('input[name="quyen"]:checked', f).map((i) => i.value),
  };
  try {
    if (nhanSu.dangSua) {
      await api(`/vai-tro/${nhanSu.dangSua.id}`, { method: "PUT", body: JSON.stringify(than) });
      toast("Đã lưu vai trò.");
    } else {
      await api("/vai-tro", { method: "POST", body: JSON.stringify(than) });
      toast("Đã tạo vai trò.");
    }
    $("#nsPanelSua").hidden = true;
    await loadNhanSu();
  } catch (err) { toast(err.message, true); }
});

$("#nsVaiTro")?.addEventListener("click", async (e) => {
  const sua = e.target.closest("[data-suavai]");
  if (sua) {
    nsMoSua(nhanSu.vaiTro.find((v) => v.id === sua.dataset.suavai));
    return;
  }
  const tt = e.target.closest("[data-trangthaivai]");
  if (tt) {
    if (await nsvDoiTrangThaiVai(nhanSu.vaiTro.find((v) => v.id === tt.dataset.trangthaivai))) {
      await loadNhanSu();
    }
    return;
  }
  const xoa = e.target.closest("[data-xoavai]");
  if (!xoa) return;
  const v = nhanSu.vaiTro.find((x) => x.id === xoa.dataset.xoavai);
  // Cùng hộp xác nhận với tab Vai trò mới (24c): nói điều sẽ xảy ra, không
  // dùng confirm() của trình duyệt (UX-12-04).
  if (await nsvXoaVaiTro(v)) await loadNhanSu();
});

$("#nsNguoi")?.addEventListener("click", async (e) => {
  /*
   * Khoá / mở khoá ngay trên dòng. API đã có từ lâu nhưng không màn hình
   * nào gọi tới — nghĩa là nhân viên nghỉ việc chỉ chặn được bằng cách vào
   * psql gõ tay, và việc phải gõ tay là việc người ta hoãn lại.
   *
   * Lời xác nhận nói ĐIỀU SẼ XẢY RA (phiên đang mở bị đá ra ngay), không
   * hỏi "có chắc không" — câu ấy không mang thông tin nào.
   */
  const kh = e.target.closest("[data-khoa]");
  if (kh) {
    const ten = kh.dataset.khoa;
    const dangKhoa = !!kh.dataset.dangkhoa;
    const loi = dangKhoa
      ? `Mở khoá “${ten}”? Họ đăng nhập lại được ngay.`
      : `Khoá “${ten}”? Mọi phiên đang mở của họ bị đá ra ngay lập tức.`;
    /* Khoá người đang giữ hội thoại/việc: hỏi chuyển việc trước — cùng một
       hàm với tab Nhân viên mới (24-nhan-su.js). */
    const n = nsv.nguoi.find((x) => x.ten_dang_nhap === ten);
    // Mở khoá cũng đi qua nsvKhoa: tài khoản mang quyền nhạy cảm phải gặp
    // đúng hộp cảnh báo ấy ở mọi màn (SEC-13-01).
    if (n) { await nsvKhoa(n, loadNhanSu); return; }
    if (!(await hoiHop({ tieu_de: loi, nut: dangKhoa ? "Mở khoá" : "Khoá", nguy_hiem: !dangKhoa }))) return;
    try {
      await api(`/nguoi-dung/${encodeURIComponent(ten)}/khoa?khoa=${!dangKhoa}`,
                { method: "POST" });
      toast(dangKhoa ? `Đã mở khoá ${ten}.` : `Đã khoá ${ten} và đá mọi phiên.`);
      await loadNhanSu();
    } catch (err) { toast(err.message, true); }
    return;
  }

  const xem = e.target.closest("[data-xemquyen]");
  if (xem) {
    try {
      const d = await api(`/nguoi-dung/${xem.dataset.xemquyen}/quyen`);
      $("#nsGiaiThichTieuDe").textContent =
        `Quyền của ${d.nguoi_dung.ho_ten || d.nguoi_dung.ten_dang_nhap}`;
      const dong = Object.entries(d.quyen);
      $("#nsGiaiThich").innerHTML = dong.length
        ? dong.map(([ma, tuVai]) => `<div class="row">
            <span class="row__flag row__flag--auto"></span>
            <div class="row__main"><b>${esc(ma)}</b>
              <span class="row__sub">cấp bởi: ${esc(tuVai.join(", "))}</span></div>
          </div>`).join("")
        : '<p class="empty">Chưa được cấp quyền nào. Người này đăng nhập được nhưng mọi màn đều trống.</p>';
      $("#nsPanelGiaiThich").hidden = false;
      $("#nsPanelGiaiThich").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) { toast(err.message, true); }
    return;
  }

  const luu = e.target.closest("[data-vtluu]");
  if (luu) {
    const id = luu.dataset.vtluu;
    const ids = $$(`[data-vtbang="${id}"] input:checked`).map((c) => c.value);
    luu.disabled = true;
    try {
      await api(`/nguoi-dung/${id}/vai-tro`, {
        method: "PUT", body: JSON.stringify({ vai_tro: ids }),
      });
      toast(ids.length ? "Đã gán vai trò." : "Đã gỡ hết vai trò — người này vào được nhưng mọi màn đều trống.");
      await loadNhanSu();
    } catch (err) { toast(err.message, true); luu.disabled = false; }
    return;
  }
  const huy = e.target.closest("[data-vthuy]");
  if (huy) { $(`[data-vtbang="${huy.dataset.vthuy}"]`)?.remove(); return; }

  const gan = e.target.closest("[data-ganvai]");
  if (!gan) return;
  const id = gan.dataset.ganvai;
  /* Bảng TICK ngay dưới dòng, không phải hộp thoại bắt gõ tên vai trò cách
     nhau bằng dấu phẩy. Một người có thể mang nhiều vai trò, nên là ô tick
     chứ không phải ô chọn một. Mở bảng thứ hai thì đóng bảng thứ nhất. */
  $$("[data-vtbang]").forEach((b) => b.remove());
  try {
    const hien = await api(`/nguoi-dung/${id}/quyen`);
    const dangCo = new Set(hien.vai_tro);
    const bang = document.createElement("div");
    bang.className = "ns-vaitro";
    bang.dataset.vtbang = id;
    bang.innerHTML = `<fieldset class="quyen__nhom"><legend>Vai trò của ${
        esc(hien.nguoi_dung.ho_ten || hien.nguoi_dung.ten_dang_nhap)}</legend>${
      nhanSu.vaiTro.map((v) => {
        const co = dangCo.has(v.ten) || (hien.vai_tro_ngung || []).includes(v.ten);
        return `<label class="quyen__o">
        <input type="checkbox" value="${esc(v.id)}"${co ? " checked" : ""}${v.dang_dung === false && !co ? " disabled" : ""}>
        <span>${esc(v.ten)}${v.dang_dung === false ? " · ngừng dùng" : ""}</span>
        <small>${esc(v.mo_ta || "")}</small></label>`;
      }).join("")}
      </fieldset>
      <div class="row__nut">
        <button type="button" class="btn btn--sm btn--primary" data-vtluu="${esc(id)}">Lưu</button>
        <button type="button" class="btn btn--sm btn--ghost" data-vthuy="${esc(id)}">Huỷ</button>
      </div>`;
    gan.closest(".row").insertAdjacentElement("afterend", bang);
  } catch (err) { toast(err.message, true); }
});

$("#nsThemNguoi")?.addEventListener("click", () => {
  $("#nsFormNguoi").classList.toggle("is-hidden");
  if (!$("#nsFormNguoi").classList.contains("is-hidden")) {
    $("#nsFormNguoi").ten_dang_nhap.focus();
  }
});

$("#nsHuyNguoi")?.addEventListener("click", () => {
  $("#nsFormNguoi").reset();
  $("#nsFormNguoi").classList.add("is-hidden");
});

/*
 * Tạo nhân viên và gán vai trò trong MỘT thao tác.
 *
 * Tách hai bước là để lại một khoảng người vừa tạo chưa có quyền gì: họ
 * đăng nhập được, thấy dashboard trống trơn, và không có gì nói cho họ biết
 * vì sao. Người tạo thì tưởng đã xong.
 *
 * Gán vai trò hỏng KHÔNG được nuốt: tài khoản đã tạo rồi, nên phải nói rõ
 * tạo xong nhưng chưa cấp quyền, chứ không phải báo lỗi chung chung khiến
 * người ta bấm tạo lại và gặp "tên đã tồn tại".
 */
$("#nsFormNguoi")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.currentTarget;
  const d = Object.fromEntries(new FormData(f).entries());
  const ten = String(d.ten_dang_nhap || "").trim();
  if (!ten) return;
  const nut = f.querySelector("button[type=submit]");
  nut.disabled = true;
  try {
    const moi = await api("/nguoi-dung", {
      method: "POST",
      body: JSON.stringify({
        ten_dang_nhap: ten,
        mat_khau: d.mat_khau,
        ho_ten: String(d.ho_ten || "").trim() || ten,
        email: String(d.email || "").trim() || null,
      }),
    });
    if (d.vai_tro_id) {
      try {
        await api(`/nguoi-dung/${moi.id}/vai-tro`, {
          method: "PUT", body: JSON.stringify({ vai_tro: [d.vai_tro_id] }),
        });
        toast(`Đã tạo ${ten} và cấp vai trò. Báo họ đổi mật khẩu ở mục Tôi.`);
      } catch (err) {
        toast(`Đã tạo ${ten} nhưng CHƯA cấp được vai trò: ${err.message}`
          + " — bấm Gán vai trò trên dòng của họ.", true);
      }
    } else {
      toast(`Đã tạo ${ten}. Chưa có vai trò nên họ vào được mà mọi màn đều trống.`);
    }
    /* Vào kênh là bước thứ ba của cùng một thao tác. Hỏng thì nói ra bằng
       đúng hậu quả, không nuốt: tài khoản và vai trò đã có rồi, thứ còn
       thiếu là họ sẽ không thấy hội thoại nào. */
    if (d.moi_kenh) {
      try {
        const ds = await api("/channel-accounts");
        const ids = (Array.isArray(ds) ? ds : []).filter((k) => k.status === "active").map((k) => k.id);
        if (ids.length) {
          await api(`/nguoi-dung/${moi.id}/kenh`, {
            method: "PUT", body: JSON.stringify({ kenh: ids, role: "agent" }),
          });
        } else {
          toast(`Chưa có kênh nào đang hoạt động để cho ${ten} vào — nối kênh xong nhớ bấm Kênh trên dòng của họ.`, true);
        }
      } catch (err) {
        toast(`Đã tạo ${ten} nhưng CHƯA cho vào kênh nào: ${err.message}`
          + " — họ sẽ không thấy hội thoại nào. Bấm Kênh trên dòng của họ.", true);
      }
    }
    f.reset();
    f.classList.add("is-hidden");
    await loadNhanSu();
  } catch (err) {
    toast(err.message, true);
  } finally {
    nut.disabled = false;
  }
});

/* ---------------- nhân sự: kênh được vào ----------------
 *
 * `account_memberships` là trục lọc mà mọi truy vấn hội thoại, khách và bộ
 * định tuyến đều siết qua — và trước đây chỉ được ghi khi ai đó bấm nối
 * kênh. Người được tạo ở màn này là thành viên của 0 kênh: vào được, thấy
 * trống, và không có gì nói vì sao. Bảng tick ngay dưới dòng, hệt bảng vai
 * trò; `owner` (người đã nối kênh) hiện khoá vì đường này không gỡ họ. */
$("#nsNguoi")?.addEventListener("click", async (e) => {
  const luu = e.target.closest("[data-kenhluu]");
  if (luu) {
    const id = luu.dataset.kenhluu;
    const ids = $$(`[data-kenhbang="${id}"] input:checked:not(:disabled)`).map((c) => c.value);
    /* MỨC TRONG KÊNH quyết định người này có đọc được SỐ ĐIỆN THOẠI và
       EMAIL của khách hay không — `manager` thì có, `agent` thì thấy
       `*******456`. Không có ô chọn này thì quản trị KHÔNG có đường nào
       cấp quyền ấy cho một trưởng nhóm, ngoài việc cấp `khach.xem_tat_ca`
       — thứ mở toang danh bạ của MỌI kênh. Đo được 14.09.2026. */
    const role = $(`[data-kenhbang="${id}"] [name=kenhrole]`)?.value || "agent";
    luu.disabled = true;
    try {
      const r = await api(`/nguoi-dung/${id}/kenh`, {
        method: "PUT", body: JSON.stringify({ kenh: ids, role }),
      });
      toast(r.so_thanh_vien
        ? `Đã lưu: vào ${r.so_thanh_vien} kênh.`
        : "Đã gỡ khỏi mọi kênh — người này sẽ không thấy hội thoại nào.");
      await loadNhanSu();
    } catch (err) { toast(err.message, true); luu.disabled = false; }
    return;
  }
  const huy = e.target.closest("[data-kenhhuy]");
  if (huy) { $(`[data-kenhbang="${huy.dataset.kenhhuy}"]`)?.remove(); return; }

  const gan = e.target.closest("[data-gankenh]");
  if (!gan) return;
  const id = gan.dataset.gankenh;
  $$("[data-kenhbang]").forEach((b) => b.remove());
  $$("[data-vtbang]").forEach((b) => b.remove());
  try {
    const d = await api(`/nguoi-dung/${id}/kenh`);
    const TT = { active: "đang hoạt động", pending: "chờ xác minh", degraded: "gián đoạn",
                 reauth_required: "cần nối lại", disabled: "đã tắt" };
    // Mức hiện tại: `owner` (người đã nối kênh) coi như `manager` — cả hai
    // đều đọc được PII, và ô chọn không hạ được owner xuống (máy chủ chặn).
    const mucHienTai = d.kenh.some((k) => k.role === "manager" || k.role === "owner")
      ? "manager" : "agent";
    const bang = document.createElement("div");
    bang.className = "ns-vaitro";
    bang.dataset.kenhbang = id;
    bang.innerHTML = `<fieldset class="quyen__nhom"><legend>Kênh ${
        esc(d.nguoi_dung.ho_ten || d.nguoi_dung.ten_dang_nhap)} được vào</legend>
      <label class="field" style="margin-bottom:10px">
        <span>Mức trong kênh <em class="hint">quyết định có đọc được số điện thoại và email của khách không</em></span>
        <select name="kenhrole">
          <option value="agent"${mucHienTai === "agent" ? " selected" : ""}>Nhân viên — thấy tên khách, số điện thoại bị che (*******456)</option>
          <option value="manager"${mucHienTai === "manager" ? " selected" : ""}>Trưởng nhóm — đọc được đầy đủ số điện thoại và email</option>
        </select>
      </label>${
      d.kenh.length ? d.kenh.map((k) => `<label class="quyen__o">
        <input type="checkbox" value="${esc(k.id)}"${k.thanh_vien ? " checked" : ""}${
          k.role === "owner" ? " disabled" : ""}>
        <span>${esc(k.display_name)}</span>
        <small>${esc(k.channel)} · ${esc(TT[k.status] || k.status)}${
          k.role === "owner" ? " · đã nối kênh này, không gỡ ở đây" : ""}</small></label>`).join("")
      : '<p class="empty">Chưa nối kênh nào. Nối ở Cấu hình chung → Kết nối & Tích hợp rồi quay lại.</p>'}
      </fieldset>
      <div class="row__nut">
        <button type="button" class="btn btn--sm btn--primary" data-kenhluu="${esc(id)}">Lưu</button>
        <button type="button" class="btn btn--sm btn--ghost" data-kenhhuy="${esc(id)}">Huỷ</button>
      </div>`;
    gan.closest(".row").insertAdjacentElement("afterend", bang);
  } catch (err) { toast(err.message, true); }
});

/* ---------------- vòng làm mới ---------------- */

async function dongBoQuyen() {
  try {
    const nguoi = await api("/toi");
    const moi = new Set(nguoi.quyen || []);
    const cu = state.toiQuyen;
    const khac = !cu || cu.size !== moi.size || [...moi].some((q) => !cu.has(q));
    if (khac) {
      state.toiId = nguoi.id;
      state.toiQuyen = moi;
      if (!coQuyen("hoi_thoai.doc") && state.stream) {
        state.stream.close();
        state.stream = null;
      } else if (coQuyen("hoi_thoai.doc") && !state.stream) {
        startInboxStream();
      }
      apDungQuyenMenu();
    }
  } catch { /* bỏ qua khi mất mạng tạm thời; api() đã tự xử lý 401 */ }
}

async function refresh() {
  // Chuông chạy RIÊNG, không await: nó tự nuốt lỗi của mình, và một màn
  // hỏng ở dưới không được làm chuông đứng (19-thong-bao.js).
  taiSoThongBao();
  try {
    await dongBoQuyen();
    if (coQuyen("hoi_thoai.doc")) await loadOverview();
    // Mô-đun đăng ký SAU lần đầu tab hiện vẫn được gắn ở nhịp kế tiếp.
    ganTabDangHien();
    if (state.view === "hoithoai") await loadConversations();
    if (state.view === "khachhang") { await loadTruongKhach(); await loadContacts(); }
    if (state.view === "donhang") await loadOrders();
    if (state.view === "kho") await loadKho();
    if (state.view === "sohieu") {    // nhãn hiển thị: "Phân tích"
      if (!state.ptDaTai) await loadPhanTich();
    }
    /* Màn có tab: nạp THEO TAB đang hiện, không theo màn — mỗi màn cài đặt
       gộp ba bốn màn cũ, nạp cả màn là kéo dữ liệu cho ba tab không ai nhìn.
       `dangMo(id)` = tab đang hiện VÀ chưa bị mô-đun gắn vào thay thế;
       `tabDangHien(id)` cho các khối luôn ở lại dù có mô-đun gắn vào.
       Tab gộp nhiều nguồn thì mỗi nguồn kèm `coQuyen`: thiếu một quyền mà
       vẫn gọi là một 403 chặn mọi loader phía sau, mỗi 6 giây. */
    if (dangMo("cv-ca-truc")) { await loadTongQuanCa(); }
    if (dangMo("cv-danh-sach")) await loadCongViec();
    if (tabDangHien("cc-nhan")) {
      if (coQuyen("khach.doc") || $("#truong-ds")) await loadTruongKhach();
    }
    if (dangMo("cc-tu-dong")) { await loadMauNhanh(); await loadQuyTac(); }
    if (tabDangHien("cc-ket-noi") && coQuyen("kenh.doc")) {
      if (coQuyen("agent.doc")) await loadHoSoAgent();
      await loadSucKhoeKenh(); await loadKetNoi();
    }
    if (dangMo("cc-ket-noi")) {
      await loadCaiDatApi();
      if (coQuyen("don.doc")) await loadErpCauHinh();
      if (coQuyen("tich_hop.doc")) await loadTichHop();
    }
    if (dangMo("cc-sla")) { await loadDinhTuyen(); await loadCaiDatApi(); }
    if (dangMo("cc-dieu-phoi")) await loadDinhTuyen();
    if (tabDangHien("ai-co-ban")) {
      if (coQuyen("cau_hinh.doc")) await loadCauHinh();
      if (coQuyen("agent.doc")) await loadHoSoAgent();
    }
    if (tabDangHien("ai-co-ban") && !daGan("ai-co-ban-nha-cung-cap")) await loadCaiDatApi();
    if (dangMo("ai-tri-thuc")) await loadDocs();
    if (dangMo("ai-ky-nang")) await loadKyNang();
    if (dangMo("ai-phong-thu") && !state.phongThuDaTai) await loadPhongThu();
    if (dangMo("ns-nhan-vien") || dangMo("ns-vai-tro")) await loadNhanSu();
    if (tabDangHien("ns-lich-ca")) await loadLichCa();
    if (tabDangHien("ns-vai-tro")) await loadTamNhin();
    if (dangMo("ht-suc-khoe")) await loadHeThong();
    if (dangMo("ht-sao-luu")) {
      await loadYeuCauChuThe();
      if (coQuyen("khach.pii")) { await loadPdpdPolicy(); await loadRetention(); }
      await loadCaiDatApi();
    }
    if (tabDangHien("ht-nhat-ky") && typeof nkLamMoi === "function") await nkLamMoi();
  } catch (e) {
    toast("Không nối được máy chủ: " + e.message, true);
  }
}

function startInboxStream() {
  if (!("EventSource" in window) || !coQuyen("hoi_thoai.doc") || state.stream) return;
  const stream = new EventSource("/api/inbox/events");
  state.stream = stream;      // để api() đóng được khi phiên hết
  const schedule = () => {
    clearTimeout(inboxRefreshTimer);
    inboxRefreshTimer = setTimeout(async () => {
      taiSoThongBao();
      try {
        if (coQuyen("hoi_thoai.doc")) await loadOverview();
        if (state.view === "hoithoai") await loadConversations();
        if (state.view === "khachhang") await loadContacts();
      } catch { /* EventSource tự nối lại; polling 6 giây vẫn là fallback. */ }
    }, 120);
  };
  /* Mọi sự kiện SLA máy chủ phát (agent/omnichannel/sla.py) phải có ở đây:
     thiếu `sla.resolution_breached` là hội thoại trễ hạn giải quyết chỉ hiện
     ra ở nhịp 6 giây sau — hoặc không bao giờ, khi tab đang ở màn khác. */
  ["message.created", "message.sent", "conversation.updated", "conversation.takeover",
    "conversation.released", "conversation.priority_changed",
    "sla.first_response_warning", "sla.first_response_breached",
    "sla.resolution_warning", "sla.resolution_breached",
    "sla.handover_response_warning", "sla.handover_response_breached"]
    .forEach((topic) => stream.addEventListener(topic, schedule));
  /* Màn Phân tích không theo nhịp 6 giây; sự kiện SLA mới thì đánh dấu để
     lần tới mở màn (hoặc đang mở) tính lại. */
  ["sla.first_response_breached", "sla.resolution_breached",
    "sla.first_response_warning", "sla.resolution_warning",
    "sla.handover_response_warning", "sla.handover_response_breached"]
    .forEach((topic) => stream.addEventListener(topic, () => {
      state.ptDaTai = false;
    }));
  window.addEventListener("beforeunload", () => stream.close(), { once: true });
}

// Chỉ bắt đầu vòng làm mới SAU KHI xác nhận có phiên và áp quyền menu (01b-dieu-huong.js).
kiemPhien().then((co) => {
  if (!co) return;
  apDungQuyenMenu();
  window.khoiPhucUrl?.();
  refresh();
  startInboxStream();
  state.timer = setInterval(refresh, 6000);
});

/* Trung tâm kết nối native. Secret chỉ đi từ form tới vault; response không
   chứa credential nên DOM cũng không có gì để vô tình làm lộ. */
function moManKetNoi() {
  doiMan("cc-ket-noi");
}

/*
 * Địa chỉ CÔNG KHAI của hệ thống, do máy chủ báo qua overview.
 *
 * Trình duyệt chỉ biết `location.origin` — tức `http://127.0.0.1:8000` khi
 * người vận hành mở dashboard tại chỗ. Meta và Zalo KHÔNG BAO GIỜ gọi vào
 * được địa chỉ đó, nhưng copy nó dán vào Meta thì lỗi báo về chỉ nói "không
 * xác minh được URL" — không nói vì sao.
 *
 * Chưa dựng tunnel thì máy chủ vẫn trả localhost, và lúc đó hiện
 * `location.origin` cũng đúng — nên đường lui giữ nguyên hành vi cũ.
 */
let PUBLIC_BASE = "";

function goc_cong_khai() {
  return (PUBLIC_BASE || location.origin).replace(/\/+$/, "");
}

/* Danh sách tài khoản kênh (loadKetNoi và các hằng của nó) đã tách sang
 * 18a-ket-noi-tai-khoan.js: tệp này quá 1000 dòng, và màn Kết nối là một
 * miền màn hình riêng. */

/*
 * Quét QR Zalo cá nhân.
 *
 * VÌ SAO PHẢI HỎI LẠI, KHÔNG DÙNG NGAY PHẢN HỒI CỦA /qr
 * ------------------------------------------------------
 * Sidecar trả lời `login-qr` NGAY khi nhận việc, còn ảnh QR thì tới sau —
 * nó đến qua callback của thư viện Zalo vài trăm mili giây sau đó. Nên lúc
 * `/qr` trả về, `qr_image` luôn null.
 *
 * Bản trước đọc đúng phản hồi ấy rồi hiện toast "chờ sidecar cập nhật trạng
 * thái" và dừng lại. Người dùng nhìn một dòng chữ, không có gì để quét, và
 * không có gì gợi ý bước tiếp theo — nút bấm xong coi như hỏng.
 *
 * Ảnh nằm ở `/status`. Hỏi lại theo nhịp cho tới khi có ảnh, rồi tiếp tục
 * hỏi cho tới khi phiên `connected` để đóng khung lại đúng lúc.
 */
const QR_NHIP_MS = 2000;
const QR_TOI_DA_LUOT = 60;          // ~2 phút, dài hơn hạn sống của một mã QR

async function quetQR(accountId) {
  const khung = $("#qrbox");
  if (khung) khung.remove();
  document.body.insertAdjacentHTML("beforeend", `
    <div class="qrbox" id="qrbox">
      <div class="qrbox__panel">
        <h3>Quét bằng ứng dụng Zalo</h3>
        <div id="qrslot"><p class="empty">Đang xin mã từ sidecar…</p></div>
        <p class="qrbox__hint">Mở Zalo trên điện thoại → Thêm → Quét mã QR</p>
        <button type="button" class="btn" id="qrclose">Đóng</button>
      </div>
    </div>`);
  const dong = () => { const b = $("#qrbox"); if (b) b.remove(); loadKetNoi(); };
  $("#qrclose").addEventListener("click", dong);

  const slot = () => $("#qrslot");
  try {
    await api(`/channel-accounts/${accountId}/zalo-personal/qr`, { method: "POST" });
  } catch (e) {
    if (slot()) slot().innerHTML = `<p class="empty">Không xin được mã: ${esc(e.message)}</p>`;
    return;
  }

  let daHienAnh = false;
  for (let luot = 0; luot < QR_TOI_DA_LUOT; luot += 1) {
    if (!$("#qrbox")) return;                 // người dùng đã đóng khung
    await new Promise((r) => setTimeout(r, QR_NHIP_MS));
    let st;
    try { st = await api(`/channel-accounts/${accountId}/zalo-personal/status`); }
    catch (e) { continue; }                   // sidecar bận, thử lại nhịp sau

    if (st.qr_image && !daHienAnh) {
      daHienAnh = true;
      // Sidecar trả ảnh dạng base64 thuần hoặc đã có tiền tố data:.
      const src = String(st.qr_image).startsWith("data:")
        ? st.qr_image : `data:image/png;base64,${st.qr_image}`;
      if (slot()) slot().innerHTML = `<img alt="Mã QR đăng nhập Zalo" src="${esc(src)}">`;
    }
    if (st.status === "qr_scanned" && slot()) {
      slot().innerHTML = '<p class="empty">Đã quét. Đang xác nhận trên điện thoại…</p>';
    }
    if (st.status === "connected") {
      toast("Đã kết nối Zalo cá nhân. Phiên được lưu mã hoá trong vault.");
      dong();
      return;
    }
    if (st.status === "qr_expired") {
      if (slot()) slot().innerHTML = '<p class="empty">Mã QR hết hạn. Đóng rồi bấm Quét QR lại.</p>';
      return;
    }
  }
  if (slot()) slot().innerHTML = '<p class="empty">Hết thời gian chờ. Đóng rồi thử lại.</p>';
}

/*
 * Kết nối tài khoản kênh — mỗi kênh một bộ trường riêng.
 *
 * VÌ SAO KHÔNG DÙNG CHUNG MỘT FORM CHO SÁU KÊNH
 * ----------------------------------------------
 * Bản đầu hiện đủ sáu ô cho mọi kênh, với nhãn gộp kiểu "Refresh token /
 * sidecar secret / widget secret". Người vận hành phải tự đoán ô nào dành
 * cho kênh mình, và bốn ô để trống mà không có gì nói ra điều đó.
 *
 * Nối tài khoản là việc làm MỘT LẦN cho mỗi kênh, với những chuỗi dài
 * giống hệt nhau. Sai ở đây không nổ: credential vẫn được mã hoá, tài
 * khoản vẫn hiện trên dashboard, chỉ có tin khách là không bao giờ tới —
 * và có thể nhiều ngày sau mới ai đó nhận ra.
 *
 * Ba lớp chặn ba kiểu sai khác nhau:
 *   1. chỉ hiện ô kênh đó cần   -> không dán nhầm ô
 *   2. nhãn + chỉ dẫn lấy ở đâu -> không dán nhầm giá trị
 *   3. cắt khoảng trắng thừa    -> không hỏng vì một dấu cách vô hình
 *
 * Lớp 3 nghe vặt nhưng là lỗi kinh điển: copy từ trang web thường dính
 * khoảng trắng cuối, sai một byte là HMAC hỏng, và thông báo lỗi của
 * provider không bao giờ nói "bạn thừa một dấu cách".
 */
const KENH_TRUONG = {
  zalo_personal: {
    // KHÔNG hỏi gì cả — chỉ cần đặt tên rồi quét QR.
    //
    // Trước đây ô này bắt người dùng "mở file .env copy dòng
    // ZALO_SIDECAR_SECRET". Nhưng đó là bí mật của MÁY CHỦ: mọi tài khoản
    // Zalo dùng chung một giá trị, và người dùng không có `.env` để mở.
    // Máy chủ tự điền — xem agent/omnichannel/bi_mat_may_chu.py
    truong: [],
    ke_tiep: 'Lưu xong, bấm "Quét QR" trên thẻ tài khoản rồi quét bằng app Zalo.',
  },
  zalo_oa: {
    truong: [
      {
        o: "external_account_id", nhan: "OA ID", bat_buoc: true,
        goi_y: "Zalo OA Console → Thông tin OA → OA ID"
      },
      {
        o: "app_id", nhan: "App ID", bat_buoc: true,
        goi_y: "Zalo Developers → Ứng dụng của bạn → App ID"
      },
      {
        o: "app_secret", nhan: "Secret key", bat_buoc: true,
        goi_y: "Zalo Developers → Ứng dụng → Secret Key"
      },
      {
        o: "secondary_secret", nhan: "Refresh token", bat_buoc: true,
        goi_y: "Zalo OA Console → sau khi cấp quyền cho ứng dụng, lấy Refresh Token"
      },
    ],
    ke_tiep: "Cần URL HTTPS công khai để Zalo gọi webhook vào.",
  },
  facebook: {
    dang_nhap: true,
    truong: [
      {
        o: "external_account_id", nhan: "Page ID", bat_buoc: true,
        goi_y: "Meta Business → Trang của bạn → Giới thiệu → ID trang"
      },
      {
        o: "access_token", nhan: "Page access token", bat_buoc: true,
        goi_y: "Meta App Dashboard → Messenger → Settings → Generate Token cho đúng Trang"
      },
      {
        o: "app_secret", nhan: "App secret", bat_buoc: true,
        goi_y: "Meta App Dashboard → Settings → Basic → App Secret"
      },
      {
        o: "verify_token", nhan: "Verify token", bat_buoc: true,
        goi_y: "Chuỗi bạn TỰ ĐẶT. Phải dán đúng chuỗi này vào Meta khi đăng ký webhook"
      },
    ],
    ke_tiep: "Cần URL HTTPS công khai, rồi đăng ký webhook trong Meta App Dashboard.",
  },
  instagram: {
    dang_nhap: true,
    truong: [
      {
        o: "external_account_id", nhan: "Instagram business ID", bat_buoc: true,
        goi_y: "Meta App Dashboard → Instagram → Instagram Business Account ID"
      },
      {
        o: "access_token", nhan: "Access token", bat_buoc: true,
        goi_y: "Cùng token với Trang Facebook đã liên kết Instagram"
      },
      {
        o: "app_secret", nhan: "App secret", bat_buoc: true,
        goi_y: "Meta App Dashboard → Settings → Basic → App Secret"
      },
      {
        o: "verify_token", nhan: "Verify token", bat_buoc: true,
        goi_y: "Chuỗi bạn TỰ ĐẶT, dùng chung với webhook Meta"
      },
    ],
    ke_tiep: "Instagram phải là tài khoản Business và đã liên kết một Trang Facebook.",
  },
  whatsapp: {
    truong: [
      {
        o: "external_account_id", nhan: "Phone number ID", bat_buoc: true,
        goi_y: "Meta App Dashboard → WhatsApp → API Setup → Phone number ID (KHÔNG phải số điện thoại)"
      },
      {
        o: "access_token", nhan: "Access token", bat_buoc: true,
        goi_y: "Meta App Dashboard → WhatsApp → API Setup → Temporary/Permanent token"
      },
      {
        o: "app_secret", nhan: "App secret", bat_buoc: true,
        goi_y: "Meta App Dashboard → Settings → Basic → App Secret"
      },
      {
        o: "verify_token", nhan: "Verify token", bat_buoc: true,
        goi_y: "Chuỗi bạn TỰ ĐẶT, dùng chung với webhook Meta"
      },
    ],
    ke_tiep: "Cần URL HTTPS công khai để Meta gọi webhook vào.",
  },
  webchat: {
    truong: [
      {
        o: "external_account_id", nhan: "Khoá website", bat_buoc: true,
        goi_y: "Tên ngắn không dấu để phân biệt từng website, ví dụ: web-chinh"
      },
      {
        o: "secondary_secret", nhan: "Widget secret", bat_buoc: true,
        goi_y: "Bạn tự đặt — chuỗi ngẫu nhiên từ 32 ký tự. Dùng để ký phiên của widget"
      },
    ],
    ke_tiep: "Chạy được ngay, không cần HTTPS công khai khi thử tại chỗ.",
  },
};

const O_CREDENTIAL = [
  "external_account_id", "app_id", "access_token",
  "app_secret", "verify_token", "secondary_secret",
];

function veFormKenh(kenh) {
  const cau_hinh = KENH_TRUONG[kenh];
  if (!cau_hinh) return;
  const theo_o = new Map(cau_hinh.truong.map((t) => [t.o, t]));

  for (const ten of O_CREDENTIAL) {
    const input = document.querySelector(`#connectionform [name="${ten}"]`);
    if (!input) continue;
    const khung = input.closest(".field");
    const dung = theo_o.get(ten);

    khung.classList.toggle("is-hidden", !dung);
    input.required = Boolean(dung && dung.bat_buoc);
    if (!dung) { input.value = ""; continue; }

    khung.querySelector("span").textContent =
      dung.nhan + (dung.bat_buoc ? "" : " (không bắt buộc)");

    // Chỉ dẫn lấy giá trị ở đâu. Không có nó thì người vận hành rời
    // dashboard đi tìm, quay lại dán nhầm ô — hoặc bỏ dở giữa chừng.
    let goi_y = khung.querySelector(".field__goiy");
    if (!goi_y) {
      goi_y = document.createElement("small");
      goi_y.className = "field__goiy";
      khung.appendChild(goi_y);
    }
    goi_y.textContent = dung.goi_y;
  }

  /* Kênh nối được bằng đăng nhập thì ĐỪNG đòi dán token.
   *
   * Màn hình cũ có nút "Kết nối bằng đăng nhập" ở trên và ngay dưới là bốn ô
   * token bắt buộc cho đúng kênh đó — hai thứ nói ngược nhau, và người dùng
   * làm theo cái dễ đọc hơn là form trước mắt.
   *
   * Đi đường dán tay không chỉ mất thời gian: token dán tay KHÔNG tự gia
   * hạn, nên vài tuần sau kênh chết câm mà không ai biết cho tới khi khách
   * kêu. Và `app_secret` phải đi qua trình duyệt, trong khi đường đăng nhập
   * giữ nó ở máy chủ suốt.
   *
   * Không xoá hẳn ô nhập tay: vẫn có ca cần khi app Meta chưa được duyệt,
   * hoặc khi gỡ lỗi. Nó thành đường phụ, đóng sẵn.
   */
  const khoi_tay = $("#nhap-tay");
  const nhac = $("#khuyen-dang-nhap");
  if (khoi_tay && nhac) {
    if (cau_hinh.dang_nhap) {
      khoi_tay.open = false;
      khoi_tay.querySelector("summary").textContent =
        "Nhập thủ công (nâng cao — chỉ khi không dùng được đăng nhập)";
      nhac.textContent = "Kênh này nối bằng nút \"Kết nối Facebook / Instagram "
        + "bằng đăng nhập\" ở trên: chọn Trang, hệ thống tự nhận token và tự "
        + "gia hạn. Chỉ mở phần nhập thủ công khi bạn có lý do riêng.";
      nhac.classList.remove("is-hidden");
    } else {
      khoi_tay.open = true;
      khoi_tay.querySelector("summary").textContent = "Thông tin kết nối";
      nhac.classList.add("is-hidden");
    }
  }

  /* Ô `required` nằm trong `<details>` đang ĐÓNG thì trình duyệt chặn gửi
   * form mà không hiện được lỗi ở đâu — người dùng bấm Lưu và không có gì
   * xảy ra. Kênh có đường đăng nhập thì bỏ `required` hết; phần kiểm thiếu
   * trường vẫn chạy ở `luuKetNoi`, nơi báo được bằng toast. */
  if (cau_hinh.dang_nhap) {
    for (const ten of O_CREDENTIAL) {
      const input = document.querySelector(`#connectionform [name="${ten}"]`);
      if (input) input.required = false;
    }
  }

  const chan = $("#connection-ketiep");
  if (chan) chan.textContent = cau_hinh.ke_tiep || "";
}

$('#connectionform [name="channel"]')?.addEventListener("change", (ev) =>
  veFormKenh(ev.target.value)
);
if ($("#connectionform")) veFormKenh($('#connectionform [name="channel"]').value);

$("#connectionform")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const tho = Object.fromEntries(new FormData(ev.target));
  // Cắt khoảng trắng cho MỌI giá trị, không riêng token: tên hiển thị dính
  // dấu cách đầu dòng cũng làm danh sách tài khoản trông lệch.
  const form = {};
  for (const [k, v] of Object.entries(tho)) form[k] = String(v ?? "").trim();

  const cau_hinh = KENH_TRUONG[form.channel];
  const thieu = (cau_hinh?.truong || [])
    .filter((t) => t.bat_buoc && !form[t.o])
    .map((t) => t.nhan);
  if (thieu.length) {
    /* Kênh có đường đăng nhập mà người dùng bấm Lưu với ô trống thì gần như
     * chắc chắn họ đang ở nhầm chỗ. Liệt kê bốn token còn thiếu là đẩy họ đi
     * tìm những chuỗi mà hệ thống tự lấy được. */
    toast(cau_hinh?.dang_nhap
      ? 'Kênh này nối bằng nút "Kết nối Facebook / Instagram bằng đăng nhập" ở trên.'
      : "Còn thiếu: " + thieu.join(", "), true);
    return;
  }

  if (form.channel === "webchat") {
    /* Kênh web cần ĐỊA CHỈ WEBSITE được phép mở khung chat; form này không
     * có ô ấy, và kênh lưu thiếu nó bị máy chủ từ chối mọi phiên (403) —
     * khung chat hiện ra mà khách gõ gì cũng không vào (đo 19.11.2026). */
    toast('Kênh website nối bằng nút "Chat trên website" ở mục Nối kênh mới.', true);
    return;
  }

  const credentials = {};
  for (const key of ["app_id", "access_token", "verify_token"]) {
    if (form[key]) credentials[key] = form[key];
  }
  if (form.app_secret) {
    if (form.channel === "zalo_oa") credentials.secret_key = form.app_secret;
    else credentials.app_secret = form.app_secret;
  }
  if (form.secondary_secret) {
    if (form.channel === "zalo_oa") credentials.refresh_token = form.secondary_secret;
    else if (form.channel === "webchat") credentials.widget_secret = form.secondary_secret;
  }

  let account;
  try {
    account = await api("/channel-accounts", {
      method: "POST", body: JSON.stringify({
        channel: form.channel, display_name: form.display_name,
        external_account_id: form.external_account_id || null,
        capabilities: { send_text: true, receive_message: true }, metadata: {}, credentials,
      })
    });
  } catch (e) { toast(e.message, true); return; }

  ev.target.reset();
  veFormKenh($('#connectionform [name="channel"]').value);
  $("#connection-create").classList.add("is-hidden");

  // XÁC MINH NGAY, không đợi người bấm nút riêng.
  //
  // Lưu xong mà không kiểm thì người dùng tưởng đã xong. Credential sai chỉ
  // lộ ra khi khách nhắn mà không ai nhận — có thể nhiều ngày sau, và lúc
  // đó không ai còn nhớ mình đã dán gì vào đâu.
  //
  // Zalo cá nhân là ngoại lệ: nó chưa có gì để xác minh cho tới khi quét QR.
  if (form.channel === "zalo_personal") {
    toast('Đã lưu. Bấm "Quét QR" trên thẻ tài khoản để đăng nhập Zalo.');
    loadKetNoi();
    return;
  }
  try {
    /* `/verify` trả 200 kèm `{ok:false}` khi provider từ chối — không ném
     * lỗi. Không đọc `ok` thì credential sai được báo XANH "xác minh xong":
     * xanh giả, lộ ra nhiều ngày sau khi khách nhắn mà không ai nhận. Cùng
     * cách đọc với nút "Xác minh provider" trên thẻ tài khoản. */
    const kq = await api(`/channel-accounts/${account.id}/verify`, { method: "POST" });
    toast(kq && kq.ok ? "Đã lưu và xác minh xong với provider."
      : `Đã lưu, nhưng chưa xác minh được: ${lyDoKetNoi(kq || {})} — kiểm lại credential.`,
      !(kq && kq.ok));
  } catch (e) {
    toast("Đã lưu, nhưng provider từ chối: " + e.message + " — kiểm lại credential.", true);
  }
  loadKetNoi();
});


/*
 * Kết nối Facebook/Instagram bằng ĐĂNG NHẬP.
 *
 * Mở cửa sổ mới thay vì chuyển hướng cả trang: người dùng đang ở giữa việc
 * cấu hình, và kéo họ ra khỏi dashboard rồi thả về là mất ngữ cảnh. Cửa sổ
 * con tự đóng và tự làm mới trang cha khi xong.
 */
$("#btn-oauth-meta")?.addEventListener("click", async () => {
  const nut = $("#btn-oauth-meta");
  nut.disabled = true;
  try {
    const r = await api("/connect/meta/start");
    if (!r.url) throw new Error("Máy chủ không trả về địa chỉ đăng nhập");
    // Mở TRƯỚC khi await gì thêm: trình duyệt chỉ cho mở cửa sổ mới trong
    // nhịp xử lý cú bấm, chờ lâu là bị chặn pop-up.
    const cua_so = window.open(r.url, "ketnoi_meta", "width=620,height=740");
    if (!cua_so) {
      toast("Trình duyệt đã chặn cửa sổ. Cho phép pop-up rồi thử lại.", true);
    }
  } catch (e) {
    toast(e.message, true);
  } finally {
    nut.disabled = false;
  }
});

/*
 * Kết nối Zalo OA bằng CẤP QUYỀN. Cùng khuôn với Meta ở trên.
 *
 * Khác một chỗ đáng nói: cửa sổ con KHÔNG tự đóng khi xong, vì nó còn hiện
 * địa chỉ webhook người dùng phải dán sang Zalo Developers — Zalo không có
 * API đăng ký webhook. Đóng hộ họ là lấy mất thứ duy nhất làm chiều nhận
 * tin chạy được.
 */
$("#btn-oauth-zalo-oa")?.addEventListener("click", async () => {
  const nut = $("#btn-oauth-zalo-oa");
  nut.disabled = true;
  try {
    const r = await api("/connect/zalo-oa/start");
    if (!r.url) throw new Error("Máy chủ không trả về địa chỉ cấp quyền");
    const cua_so = window.open(r.url, "ketnoi_zalo_oa", "width=620,height=760");
    if (!cua_so) {
      toast("Trình duyệt đã chặn cửa sổ. Cho phép pop-up rồi thử lại.", true);
    }
  } catch (e) {
    toast(e.message, true);
  } finally {
    nut.disabled = false;
  }
});
/* ---------------- kỹ năng (skill) và plugin ---------------- */

const RUI_RO_NHAN = { doc: "đọc", ghi_nhan: "ghi nhận", hanh_dong: "HÀNH ĐỘNG" };
const NHOM_NHAN = {
  tu_van: "Tư vấn", don_hang: "Đơn hàng", sau_ban: "Sau bán",
  con_nguoi: "Con người",
};

/* Bốn loại plugin, nói bằng tiếng Việt. Máy chủ chỉ biết mã (`tra_bang`…);
 * người vận hành chỉ cần biết nhãn. Bảng này là chỗ DUY NHẤT dịch hai chiều,
 * nên thêm loại thứ năm ở máy chủ mà quên đây thì test đọc form sẽ đỏ.
 *
 * `tham_so` là tham số mặc định: model điền gì vào công cụ. Người vận hành
 * hầu như không cần đụng — hai loại tra cứu luôn nhận đúng một thứ (điều
 * khách hỏi), chuyển người thì không nhận gì. Chỉ gọi API mới cần tự đặt,
 * vì tên tham số phải khớp chỗ `{ma}` trong địa chỉ. */
const PLUGIN_LOAI = {
  tra_bang: {
    nhan: "Tra bảng hỏi → đáp",
    giai_thich: "Bạn nạp một bảng hai cột. Khách hỏi trúng cột trái, agent trả lời bằng cột phải. Không khớp thì agent nói chưa có thông tin, không đoán.",
    tham_so: { ten: "khoa", mo_ta: "Điều khách đang hỏi, ví dụ tên sản phẩm hay tên chi nhánh" },
    thu: "Kem chống nắng",
  },
  tra_tai_lieu: {
    nhan: "Hỏi kho tri thức, giới hạn một nhóm tài liệu",
    giai_thich: "Như kỹ năng tìm kiến thức có sẵn, nhưng chỉ tra trong những tài liệu có tên chứa mẩu chữ bạn đặt. Dùng khi một chủ đề cần nguồn riêng, không lẫn tài liệu khác.",
    tham_so: { ten: "cau_hoi", mo_ta: "Câu hỏi của khách, giữ nguyên ý" },
    thu: "Bảo hành bao lâu?",
  },
  chuyen_chuyen_biet: {
    nhan: "Chuyển người kèm lý do riêng",
    giai_thich: "Gặp đúng tình huống này, agent dừng lại và giao cho người trực kèm một câu lý do bạn viết sẵn. Không tốn tiền, không trả lời thay.",
    tham_so: null,
    thu: "",
  },
  goi_api_doc: {
    nhan: "Gọi một hệ thống ngoài (chỉ đọc)",
    giai_thich: "Agent GET một địa chỉ HTTPS bạn cho phép và đọc kết quả. Máy chủ đó phải nằm trong KY_NANG_HOST_CHO_PHEP ở .env — lớp chặn này cố ý nằm ngoài dashboard.",
    tham_so: { ten: "ma", mo_ta: "Giá trị điền vào chỗ {ma} trong địa chỉ" },
    thu: "SP001",
  },
};

/* Mẫu có sẵn — người vận hành SỬA chứ không VIẾT, và đó là khác biệt giữa
 * dùng được và bỏ đó. Mỗi mẫu là một bản mô tả hoàn chỉnh; test đưa từng
 * mẫu qua `doc_ban_mo_ta` thật, nên mẫu sai không lọt ra được.
 *
 * Khoá mẫu phải ĐỦ RIÊNG: danh mục cửa hàng có bốn sản phẩm chứa chữ
 * "serum", nên một dòng "serum" trả lời thay cho cả bốn — chắc nịch, không
 * mơ hồ, nên cũng không có nhánh hỏi lại nào chạy. */
const PLUGIN_MAU = {
  bao_hanh: {
    nhan: "Bảo hành theo dòng sản phẩm",
    ten: "tra_bao_hanh",
    loai: "tra_bang",
    mo_ta: "Tra thời hạn bảo hành và hạn dùng sau khi mở nắp của một dòng sản phẩm theo tên dòng. Không dùng cho câu hỏi về đổi trả.",
    tham_so: [{ ten: "khoa", mo_ta: "Tên dòng sản phẩm khách hỏi", bat_buoc: true }],
    cau_hinh: { bang: {
      "Kem Chống Nắng": "12 tháng sau khi mở nắp",
      "Sữa Rửa Mặt": "12 tháng sau khi mở nắp",
      "Nước Tẩy Trang": "12 tháng sau khi mở nắp",
    } },
  },
  dia_chi: {
    nhan: "Địa chỉ và giờ mở cửa",
    ten: "tra_dia_chi_cua_hang",
    loai: "tra_bang",
    mo_ta: "Tra địa chỉ và giờ mở cửa của một chi nhánh theo tên khu vực hoặc tên đường. Không dùng cho câu hỏi giao hàng.",
    tham_so: [{ ten: "khoa", mo_ta: "Tên khu vực, quận hoặc tên đường khách hỏi", bat_buoc: true }],
    cau_hinh: { bang: {
      "Dĩ An": "90 Cây Da Xề, Đông Hoà, Dĩ An — 8h đến 21h hằng ngày",
      "Thủ Đức": "Số 1 Võ Văn Ngân, Thủ Đức — 8h đến 21h hằng ngày",
    } },
  },
  ban_buon: {
    nhan: "Chuyển bộ phận bán buôn",
    ten: "chuyen_ban_buon",
    loai: "chuyen_chuyen_biet",
    mo_ta: "Khách hỏi giá sỉ, mở đại lý, hợp tác phân phối hoặc mua số lượng lớn từ 20 sản phẩm trở lên.",
    tham_so: [],
    cau_hinh: { ly_do: "Khách hỏi hợp tác bán buôn hoặc mở đại lý" },
  },
  chinh_sach: {
    nhan: "Hỏi riêng tài liệu chính sách",
    ten: "tra_chinh_sach",
    loai: "tra_tai_lieu",
    mo_ta: "Tra các câu hỏi về chính sách đổi trả, hoàn tiền và bảo hành trong đúng nhóm tài liệu chính sách của cửa hàng.",
    tham_so: [{ ten: "cau_hoi", mo_ta: "Câu hỏi của khách, giữ nguyên ý", bat_buoc: true }],
    cau_hinh: { nhom_tai_lieu: "chinh-sach", k: 4 },
  },
};

/* Tên tiếng Việt → mã máy hợp lệ với `_TEN_RE` của máy chủ: chữ thường
 * không dấu, số, gạch dưới, bắt đầu bằng chữ, 3–40 ký tự.
 *
 * Luôn trả về một mã hợp lệ kể cả khi nhãn rỗng hay toàn ký hiệu — lỗi
 * "tên không hợp lệ" của máy chủ nói về chữ thường không dấu, đúng thứ ô
 * này sinh ra để giấu đi, nên không được để nó lộ ra lần nữa. */
function sinhMaPlugin(nhan) {
  let s = String(nhan || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .replace(/đ/g, "d").replace(/Đ/g, "D").toLowerCase()
    .replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/_+/g, "_");
  if (!/^[a-z]/.test(s)) s = "kn_" + s;
  s = s.slice(0, 40).replace(/_+$/g, "");
  while (s.length < 3) s += "_x";
  return s;
}

/* Đọc chữ dán vào bảng: mỗi dòng một cặp, cách nhau bằng tab (Excel), dấu
 * hai chấm, hoặc gạch đứng. Dòng trống bỏ qua; dòng không tách được thì giữ
 * nguyên ở cột trái để người nhìn thấy và tự sửa, thay vì mất im lặng. */
function docBangDan(text) {
  const ra = [];
  for (const dong of String(text || "").split(/\r?\n/)) {
    const d = dong.trim();
    if (!d) continue;
    let k = -1;
    for (const sep of ["\t", "|", ":"]) { const t = d.indexOf(sep); if (t > 0) { k = t; break; } }
    if (k < 0) { ra.push([d, ""]); continue; }
    ra.push([d.slice(0, k).trim(), d.slice(k + 1).trim()]);
  }
  return ra;
}

function themDongBang(khoa = "", gia_tri = "") {
  const tb = $("#plugin-bang tbody");
  const tr = document.createElement("tr");
  tr.innerHTML = `<td><input class="plugin-bang__khoa" placeholder="Hồ Chí Minh | Sài Gòn | TPHCM" maxlength="200"></td>
    <td><input class="plugin-bang__gia" placeholder="12 tháng sau khi mở nắp" maxlength="500"></td>
    <td><button type="button" class="btn btn--sm btn--ghost" data-bang-xoa title="Bỏ dòng">✕</button></td>`;
  tr.querySelector(".plugin-bang__khoa").value = khoa;
  tr.querySelector(".plugin-bang__gia").value = gia_tri;
  tb.appendChild(tr);
  return tr;
}

function docBang() {
  const bang = {};
  for (const tr of document.querySelectorAll("#plugin-bang tbody tr")) {
    const k = tr.querySelector(".plugin-bang__khoa").value.trim();
    const v = tr.querySelector(".plugin-bang__gia").value.trim();
    if (!k && !v) continue;
    if (!k || !v) throw new Error(`Dòng "${k || v}" thiếu một bên — cần đủ cả "khách hỏi về" và "agent trả lời".`);
    if (bang[k] !== undefined) throw new Error(`"${k}" xuất hiện hai lần trong bảng. Giữ một dòng thôi.`);
    bang[k] = v;
  }
  return bang;
}

function datBang(bang) {
  $("#plugin-bang tbody").innerHTML = "";
  for (const [k, v] of Object.entries(bang || {})) themDongBang(k, v);
  if (!Object.keys(bang || {}).length) { themDongBang(); themDongBang(); }
}

function themDongCauThu(hoi = "", mong_doi = "") {
  const tr = document.createElement("tr");
  tr.innerHTML = `<td><input class="cauthu__hoi" placeholder="đi biển" maxlength="200"></td>
    <td><input class="cauthu__mong" placeholder="kháng nước" maxlength="200"></td>
    <td><button type="button" class="btn btn--sm btn--ghost" data-cauthu-xoa title="Bỏ câu thử">✕</button></td>`;
  tr.querySelector(".cauthu__hoi").value = hoi;
  tr.querySelector(".cauthu__mong").value = mong_doi;
  $("#plugin-cauthu tbody").appendChild(tr);
  return tr;
}

function docCauThu() {
  const ra = [];
  for (const tr of document.querySelectorAll("#plugin-cauthu tbody tr")) {
    const hoi = tr.querySelector(".cauthu__hoi").value.trim();
    const mong = tr.querySelector(".cauthu__mong").value.trim();
    /* Cột phải để trống là CÓ NGHĨA: câu ấy phải không khớp. Chỉ bỏ dòng
     * khi cả hai ô đều trống. */
    if (!hoi) continue;
    ra.push({ hoi, mong_doi: mong });
  }
  return ra;
}

function datCauThu(ds) {
  $("#plugin-cauthu tbody").innerHTML = "";
  for (const c of ds || []) themDongCauThu(c.hoi, c.mong_doi);
}

/* Kết quả câu thử sau mỗi lần Lưu. Trượt thì phải NHÌN THẤY, nên nó nằm
 * ngay ô kết quả chứ không phải một toast biến mất sau ba giây. */
function hienCauThu(ds) {
  if (!ds || !ds.length) return "";
  const truot = ds.filter((x) => !x.dat);
  const dong = (x) => `<div class="row">
      <span class="row__flag ${x.dat ? "row__flag--auto" : "row__flag--halt"}"></span>
      <span class="row__body">
        <span class="row__title">${x.dat ? "Đạt" : "TRƯỢT"}: ${esc(x.hoi)}</span>
        <span class="row__sub row__sub--thu">${x.mong_doi
          ? "mong đợi có: " + esc(x.mong_doi)
          : "mong đợi KHÔNG khớp dòng nào"} · agent trả: ${esc(x.nhan_duoc)}</span>
      </span>
    </div>`;
  return `<p class="panel__note${truot.length ? " plugin-loi" : ""}">Câu thử: ${
    ds.length - truot.length}/${ds.length} đạt${
    truot.length ? " — sửa bảng hoặc sửa câu thử cho khớp lại." : "."}</p>`
    + ds.map(dong).join("");
}

/* Tên kỹ năng viết hoa cột trái để nhìn ra mẫu, nhưng mã máy mới là thứ gửi
 * đi — hiện nó ngay dưới ô để không có bất ngờ lúc lưu. */
function capNhatMaPlugin() {
  const f = $("#pluginform");
  if (!f) return;
  /* Ô tên còn trống thì hiện gạch ngang, không hiện mã.
   *
   * `sinhMaPlugin("")` buộc phải trả một mã HỢP LỆ vì máy chủ đòi thế,
   * nhưng đem mã ấy hiện ra là người vận hành đọc được một cái tên họ
   * chưa hề đặt, và tưởng hệ thống đã quyết hộ. */
  const nhan = f.elements.nhan.value.trim();
  $("#plugin-ma").textContent = nhan ? sinhMaPlugin(nhan) : "—";
}

function doiLoaiPlugin(loai, { giuThamSo = false } = {}) {
  const f = $("#pluginform");
  const meta = PLUGIN_LOAI[loai];
  if (!f || !meta) return;
  f.elements.loai.value = loai;
  $("#plugin-loai-giaithich").textContent = meta.giai_thich;
  for (const o of f.querySelectorAll("[data-cauhinh]")) o.hidden = o.dataset.cauhinh !== loai;
  const nangCao = $("#plugin-nangcao");
  const oThu = $("#plugin-thu-o");
  if (!meta.tham_so) {
    nangCao.hidden = true;
    oThu.hidden = true;
    f.elements.tham_so_ten.value = "";
    f.elements.tham_so_mo_ta.value = "";
  } else {
    nangCao.hidden = false;
    oThu.hidden = false;
    if (!giuThamSo) {
      f.elements.tham_so_ten.value = meta.tham_so.ten;
      f.elements.tham_so_mo_ta.value = meta.tham_so.mo_ta;
    }
    f.elements.thu_gia_tri.placeholder = meta.thu;
  }
  if (loai === "tra_bang" && !$("#plugin-bang tbody tr")) datBang({});
}

/* Nạp một plugin ĐÃ LƯU ngược vào form để sửa.
 *
 * Gán `.value` cho từng ô, không dựng HTML: bảng là chữ do người vận hành
 * gõ, và nó vẫn là chuỗi đi qua máy chủ trước khi về đây.
 *
 * Ô tên nhận lại MÃ MÁY chứ không phải một nhãn tiếng Việt đoán ngược ra
 * từ nó. `sinhMaPlugin` bỏ dấu nên không có đường về; đoán bừa một nhãn
 * rồi sinh lại mã khác đi là lưu ra plugin THỨ HAI, còn bản cũ vẫn nằm đó
 * với cấu hình cũ — hỏng im lặng, đúng kiểu repo này sợ. Mã máy đi qua
 * `sinhMaPlugin` cho lại chính nó, nên lưu là ghi đè đúng chỗ. */
function napPluginVaoForm(ten, bm) {
  const f = $("#pluginform");
  if (!f || !bm) return;
  f.reset();
  f.elements.nhan.value = ten;
  f.elements.mo_ta.value = bm.mo_ta || "";
  doiLoaiPlugin(bm.loai, { giuThamSo: true });
  const t = (bm.tham_so || [])[0];
  if (t) {
    f.elements.tham_so_ten.value = t.ten || "";
    f.elements.tham_so_mo_ta.value = t.mo_ta || "";
  }
  const ch = bm.cau_hinh || {};
  if (bm.loai === "tra_bang") { datBang(ch.bang || {}); datCauThu(bm.cau_thu); }
  if (bm.loai === "tra_tai_lieu") {
    f.elements.nhom_tai_lieu.value = ch.nhom_tai_lieu || "";
    f.elements.k.value = ch.k || 4;
  }
  if (bm.loai === "chuyen_chuyen_biet") f.elements.ly_do.value = ch.ly_do || "";
  if (bm.loai === "goi_api_doc") {
    f.elements.url.value = ch.url || "";
    f.elements.han_giay.value = ch.han_giay || 5;
  }
  capNhatMaPlugin();
  $("#plugin-ketqua").innerHTML = "";
  for (const c of document.querySelectorAll("#plugin-mau .chip")) c.classList.remove("is-on");
  f.scrollIntoView({ block: "start", behavior: "smooth" });
  f.elements.mo_ta.focus();
}

function dienMauPlugin(ma) {
  const m = PLUGIN_MAU[ma];
  const f = $("#pluginform");
  if (!m || !f) return;
  f.reset();
  f.elements.nhan.value = m.nhan;
  f.elements.mo_ta.value = m.mo_ta;
  doiLoaiPlugin(m.loai);
  if (m.tham_so[0]) {
    f.elements.tham_so_ten.value = m.tham_so[0].ten;
    f.elements.tham_so_mo_ta.value = m.tham_so[0].mo_ta;
  }
  const ch = m.cau_hinh;
  if (m.loai === "tra_bang") datBang(ch.bang);
  if (m.loai === "tra_tai_lieu") { f.elements.nhom_tai_lieu.value = ch.nhom_tai_lieu; f.elements.k.value = ch.k || 4; }
  if (m.loai === "chuyen_chuyen_biet") f.elements.ly_do.value = ch.ly_do;
  if (m.loai === "goi_api_doc") { f.elements.url.value = ch.url; f.elements.han_giay.value = ch.han_giay || 5; }
  capNhatMaPlugin();
  $("#plugin-ketqua").innerHTML = "";
  for (const c of document.querySelectorAll("#plugin-mau .chip")) c.classList.toggle("is-on", c.dataset.pluginMau === ma);
  f.elements.nhan.focus();
}

/* Đọc form thành bản mô tả. Dùng chung cho nút "Chạy thử" và nút "Lưu" —
 * hai đường khác nhau đọc form theo hai cách là chạy thử một thứ rồi lưu
 * một thứ khác, và người vận hành không có cách nào biết.
 *
 * Kiểm ở đây chỉ để nói lỗi bằng câu ngắn NGAY tại ô; bộ kiểm thật vẫn là
 * `doc_ban_mo_ta` ở máy chủ, và câu lỗi của nó cũng đã là tiếng Việt. */
function docFormPlugin() {
  const f = $("#pluginform");
  const g = (n) => (f.elements[n]?.value || "").trim();
  const loai = g("loai");
  const meta = PLUGIN_LOAI[loai];
  if (!meta) throw new Error("Chọn kỹ năng này làm gì trước.");
  if (!g("nhan")) throw new Error("Đặt tên kỹ năng trước — tiếng Việt có dấu cũng được.");
  if (g("mo_ta").length < 20) throw new Error("Mô tả quá ngắn. Viết rõ khi nào agent dùng và khi nào đừng dùng (ít nhất 20 ký tự).");

  let cau_hinh = {};
  if (loai === "tra_bang") {
    cau_hinh = { bang: docBang() };
    if (!Object.keys(cau_hinh.bang).length) throw new Error("Bảng đang trống. Thêm ít nhất một dòng.");
  } else if (loai === "tra_tai_lieu") {
    if (!g("nhom_tai_lieu")) throw new Error("Chọn hoặc gõ một mẩu tên nhóm tài liệu — bỏ trống thì kỹ năng này thành bản sao của tìm kiến thức.");
    cau_hinh = { nhom_tai_lieu: g("nhom_tai_lieu"), k: parseInt(g("k") || "4", 10) };
  } else if (loai === "chuyen_chuyen_biet") {
    if (!g("ly_do")) throw new Error("Viết câu người trực sẽ đọc.");
    cau_hinh = { ly_do: g("ly_do") };
  } else if (loai === "goi_api_doc") {
    if (!g("url").startsWith("https://")) throw new Error("Địa chỉ phải bắt đầu bằng https://");
    cau_hinh = { url: g("url"), han_giay: parseFloat(g("han_giay") || "5") };
  }

  const tham_so = [];
  if (meta.tham_so) {
    const ten = g("tham_so_ten") || meta.tham_so.ten;
    const mo_ta = g("tham_so_mo_ta") || meta.tham_so.mo_ta;
    tham_so.push({ ten, mo_ta, bat_buoc: true });
  }
  return { ten: sinhMaPlugin(g("nhan")), loai, mo_ta: g("mo_ta"), tham_so, cau_hinh,
           cau_thu: loai === "tra_bang" ? docCauThu() : [] };
}

/* Kết quả chạy thử thành câu người đọc được. Đây là dữ liệu do người vận
 * hành gõ vào bảng, nhưng vẫn là chuỗi đi vào innerHTML — esc() mọi thứ. */
function hienKetQuaThu(loai, r) {
  const dong = (nhan, gt, xau = false) => `<div class="row"><span class="row__flag ${
    xau ? "row__flag--halt" : "row__flag--auto"}"></span><span class="row__body"><span class="row__title">${
    esc(nhan)}</span><span class="row__sub row__sub--thu">${esc(gt)}</span></span></div>`;
  const ghiChu = r && r.ghi_chu ? dong("Agent được dặn", r.ghi_chu) : "";
  if (!r) return dong("Không có kết quả", "", true);
  if (r.loi) return dong("Lỗi", r.loi, true) + ghiChu;
  if (loai === "chuyen_chuyen_biet" || r.can_chuyen_nhan_vien) {
    return dong("Chuyển cho người", "Lý do người trực thấy: " + (r.ly_do || "")) + ghiChu;
  }
  if (r.tim_thay === false) {
    const nhieu = Array.isArray(r.nhieu_ket_qua) && r.nhieu_ket_qua.length
      ? " Khớp nhiều dòng: " + r.nhieu_ket_qua.join(", ") : "";
    return dong("Không tìm thấy", "Agent sẽ nói chưa có thông tin, không đoán." + nhieu, true) + ghiChu;
  }
  if (loai === "tra_bang") return dong("Tìm thấy: " + (r.khoa || ""), r.gia_tri || "") + ghiChu;
  if (loai === "tra_tai_lieu" && Array.isArray(r.doan)) {
    return r.doan.map((d) => dong("Tìm thấy trong " + (d.tai_lieu || ""), d.noi_dung || "")).join("") + ghiChu;
  }
  return dong("Tìm thấy", JSON.stringify(r).slice(0, 700)) + ghiChu;
}

/* Tên tài liệu đã nạp, cho ô "nhóm tài liệu" gợi ý. Tải MỘT lần khi mở
 * màn, không theo vòng 6 giây — vòng đó vẽ lại datalist là vẽ thừa. */
async function napNhomTaiLieuPlugin() {
  if (state.pluginNhomDaTai) return;
  try {
    // `/knowledge` BẮT BUỘC account_id (gọi trơn là 422, mỗi lần mở tab Kỹ
    // năng — đo 23.11.2026). Gợi ý tên nhóm lấy từ kho DÙNG CHUNG mọi kênh.
    const ds = await api("/knowledge?account_id=00000000-0000-0000-0000-000000000000");
    $("#plugin-nhom-ds").innerHTML = ds.map((d) => `<option value="${esc(d.title)}">`).join("");
    state.pluginNhomDaTai = true;
  } catch (e) { /* không có gợi ý thì vẫn gõ tay được */ }
}

function khoiTaoFormPlugin() {
  const f = $("#pluginform");
  if (!f || f.dataset.daKhoiTao) return;
  f.dataset.daKhoiTao = "1";
  $("#plugin-loai").innerHTML = Object.entries(PLUGIN_LOAI)
    .map(([ma, m]) => `<option value="${ma}">${esc(m.nhan)}</option>`).join("");
  $("#plugin-mau").innerHTML = Object.entries(PLUGIN_MAU)
    .map(([ma, m]) => `<button type="button" class="chip" data-plugin-mau="${ma}">${esc(m.nhan)}</button>`).join("");
  doiLoaiPlugin("tra_bang");
  capNhatMaPlugin();

  f.elements.nhan.addEventListener("input", capNhatMaPlugin);
  $("#plugin-loai").addEventListener("change", (e) => doiLoaiPlugin(e.target.value));
  $("#plugin-bang-them").addEventListener("click", () => themDongBang().querySelector("input").focus());
  $("#plugin-cauthu-them").addEventListener("click", () => themDongCauThu().querySelector("input").focus());
  $("#plugin-cauthu").addEventListener("click", (e) => {
    const b = e.target.closest("[data-cauthu-xoa]");
    if (b) b.closest("tr").remove();
  });
  $("#plugin-mau").addEventListener("click", (e) => {
    const c = e.target.closest("[data-plugin-mau]");
    if (c) dienMauPlugin(c.dataset.pluginMau);
  });
  $("#plugin-bang").addEventListener("click", (e) => {
    const b = e.target.closest("[data-bang-xoa]");
    if (b) b.closest("tr").remove();
  });
  /* Dán nhiều dòng từ Excel vào bất kỳ ô nào của bảng: mỗi dòng dán thành
   * một hàng, thay cho việc gõ từng ô. */
  $("#plugin-bang").addEventListener("paste", (e) => {
    const text = e.clipboardData?.getData("text") || "";
    if (!/[\r\n\t]/.test(text)) return;
    const cap = docBangDan(text);
    if (!cap.length) return;
    e.preventDefault();
    const tr = e.target.closest("tr");
    for (const [k, v] of cap) themDongBang(k, v);
    if (tr && !tr.querySelector(".plugin-bang__khoa").value && !tr.querySelector(".plugin-bang__gia").value) tr.remove();
  });
}

$("#plugin-thu")?.addEventListener("click", async () => {
  const hop = $("#plugin-ketqua");
  try {
    const bm = docFormPlugin();
    const args = {};
    if (bm.tham_so.length) {
      const v = $("#pluginform").elements.thu_gia_tri.value.trim();
      if (!v) throw new Error("Gõ một câu khách hỏi vào ô \"Thử với câu khách hỏi\" rồi bấm Chạy thử.");
      args[bm.tham_so[0].ten] = v;
    }
    hop.innerHTML = `<p class="empty">Đang chạy thử…</p>`;
    const r = await api("/ky-nang/plugin/thu", {
      method: "POST",
      body: JSON.stringify({ ban_mo_ta: bm, args }),
    });
    hop.innerHTML = hienKetQuaThu(bm.loai, r.ket_qua);
  } catch (e) {
    hop.innerHTML = `<p class="empty plugin-loi">${esc(e.message)}</p>`;
    toast(e.message, true);
  }
});

$("#pluginform")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const bm = docFormPlugin();
    const ket = await api("/ky-nang/plugin", { method: "POST", body: JSON.stringify(bm) });
    e.target.reset();
    doiLoaiPlugin("tra_bang");
    datBang({});
    capNhatMaPlugin();
    datCauThu([]);
    $("#plugin-ketqua").innerHTML = hienCauThu(ket.cau_thu);
    for (const c of document.querySelectorAll("#plugin-mau .chip")) c.classList.remove("is-on");
    const truot = (ket.cau_thu || []).filter((x) => !x.dat).length;
    toast(truot
      ? `Đã lưu "${bm.ten}" — ${truot} câu thử TRƯỢT, xem bên dưới`
      : `Đã lưu và bật "${bm.ten}"`, !!truot);
    await loadKyNang();
  } catch (err) {
    $("#plugin-ketqua").innerHTML = `<p class="empty plugin-loi">${esc(err.message)}</p>`;
    toast(err.message, true);
  }
});

/* Ba cách thêm kỹ năng, mỗi cách một câu nói KHI NÀO dùng nó.
 *
 * Chỗ khó của màn này chưa bao giờ là số ô nhập, mà là câu "tôi nên dùng
 * đường nào". Trước đây hai form đặt cạnh nhau trông ngang hàng và không
 * chỗ nào trả lời câu đó. */
const THEM_CACH = {
  bang: {
    nhan: "Tự viết bảng hỏi đáp",
    giai_thich: "Cho số liệu ngắn của shop: phí ship, bảo hành, địa chỉ, giờ mở cửa. Bạn gõ bảng hai cột bằng tiếng Việt, không cần biết kỹ thuật. Đây là cách hay dùng nhất.",
  },
  goi: {
    nhan: "Cài gói có sẵn",
    giai_thich: "Khi một chủ đề cần cả hướng dẫn tư vấn, công cụ tra cứu và tài liệu đi cùng nhau. Gói có phiên bản và lịch sử, khôi phục được nếu bản mới tệ hơn.",
  },
  mcp: {
    nhan: "Nối máy chủ MCP",
    giai_thich: "Khi công cụ đã nằm ở hệ thống khác và bạn muốn agent gọi sang. Địa chỉ phải nằm trong danh sách cho phép ở .env, và công cụ mặc định chỉ đọc.",
  },
};

function doiCachThem(cach) {
  const meta = THEM_CACH[cach];
  if (!meta) return;
  $("#them-giaithich").textContent = meta.giai_thich;
  for (const c of document.querySelectorAll("#them-chon .chip")) {
    c.classList.toggle("is-on", c.dataset.them === cach);
  }
  for (const o of document.querySelectorAll("[data-them-o]")) {
    o.hidden = o.dataset.themO !== cach;
  }
}

/* Bốn nguồn, một hình dạng dòng.
 *
 * Kỹ năng viết sẵn và công cụ cắm thêm có hai hình dạng dữ liệu khác nhau
 * (một bên có `nhom`/`tat_thi_mat_gi`, bên kia có `loai`/`tham_so`), nên
 * hàm này chuẩn hoá về một `nguon` rồi mới vẽ. Trộn hai vòng lặp vẽ khác
 * nhau vào một danh sách là hai chỗ phải nhớ sửa mỗi lần đổi cột.
 *
 * `nguon` quyết định nút nào hiện, và điều đó KHÔNG phải để cho đẹp: chỗ
 * đi sửa mỗi loại một khác. Plugin rời sửa tại chỗ, công cụ của gói phải
 * cài lại gói, công cụ MCP phải đồng bộ lại máy chủ. Hiện nút Sửa cho cả
 * ba rồi để máy chủ từ chối là dạy người ta bỏ qua thông báo lỗi. */
function veDongKyNang(k) {
  const nguon = k.nguon;
  const bat = k.bat !== false;
  const huy_hieu = {
    viet_san: '<b class="pill">viết sẵn</b>',
    tu_tao: '<b class="pill pill--tu-tao">tự tạo</b>',
    goi: `<b class="pill">gói ${esc(k.goi || "")}</b>`,
    mcp: `<b class="pill">MCP · ${esc(k.mcp || "")}</b>`,
  }[nguon] || "";

  const truot = (k.khong_khop || []).length
    ? `<span class="row__sub row__sub--truot">
         Khách hỏi mà bảng chưa có: ${(k.khong_khop || []).map((x) =>
           /* Chữ model điền từ câu của khách, qua CSDL rồi vào innerHTML. */
           `<button type="button" class="chip" data-them-khoa="${esc(x.gia_tri)}"
              data-them-vao="${esc(k.ten)}" title="Thêm dòng này vào bảng"
              >${esc(x.gia_tri)} (${esc(String(x.so_lan))})</button>`).join(" ")}
       </span>`
    : "";

  const nut = nguon === "viet_san"
    ? (k.tat_duoc
        ? `<button type="button" class="btn btn--sm ${bat ? "btn--halt" : ""}"
             data-kynang="${esc(k.ten)}" data-bat="${bat ? "0" : "1"}">${
             bat ? "Tắt" : "Bật"}</button>`
        : "")
    : nguon === "tu_tao"
      ? `${k.ban_mo_ta ? `<button type="button" class="btn btn--sm"
             data-plugin-sua="${esc(k.ten)}">Sửa</button>
           <button type="button" class="btn btn--sm"
             data-plugin-lichsu="${esc(k.ten)}">Lịch sử</button> ` : ""}<button
             type="button" class="btn btn--sm btn--halt"
             data-plugin-xoa="${esc(k.ten)}">Xoá</button>`
      : "";

  /* Trạng thái bằng CHỮ, cùng nhãn "Đang bật/Đang tắt" với công tắc AI và
     thông báo AI ở tab Cấu hình cơ bản (UX-17-04): trước đây chỉ có vạch màu
     mép trái và một nút "Tắt" đỏ — nút hành động bị đọc nhầm thành trạng thái. */
  return `<div class="row" data-nguon="${esc(nguon)}">
      <span class="row__flag ${bat ? "row__flag--auto" : "row__flag--halt"}"></span>
      <span class="row__body">
        <span class="row__title">${esc(k.ten)} ${huy_hieu}
          ${k.muc_rui_ro === "hanh_dong" ? '<b class="pill pill--halt">HÀNH ĐỘNG</b>' : ""}
          ${nguon === "viet_san" && !k.tat_duoc ? '<b class="pill">không tắt được</b>' : ""}</span>
        <span class="row__sub">${esc(k.dong_phu)}</span>
        <span class="row__sub">${esc(k.tom_tat)}</span>
        ${k.tat_thi_mat_gi ? `<span class="row__sub"><em>Tắt thì:</em> ${esc(k.tat_thi_mat_gi)}</span>` : ""}
        ${truot}
      </span>
      <span class="row__side"><span class="tag ${bat ? "tag--auto" : "tag--halt"}">${
        bat ? "Đang bật" : "Đang tắt"}</span>${nut}</span>
    </div>`;
}

/* Gộp bốn nguồn về một hình dạng. Chuẩn hoá ở ĐÂY chứ không ở `veDongKyNang`
 * để hàm vẽ không phải biết hình dạng nào của máy chủ là của nguồn nào. */
function gopKyNang(d) {
  const ra = d.co_san.map((k) => ({
    ...k,
    nguon: "viet_san",
    dong_phu: `${NHOM_NHAN[k.nhom] || k.nhom} · ${RUI_RO_NHAN[k.muc_rui_ro] || k.muc_rui_ro}`
      + (k.can_erp ? " · cần ERP" : "")
      + (k.can_kho_tri_thuc ? " · cần kho tri thức" : "")
      + ` · gọi 7 ngày: ${k.so_lan_7_ngay || 0}`
      + (k.so_loi_7_ngay ? ` (${k.so_loi_7_ngay} lỗi)` : ""),
  }));
  for (const p of d.plugin) {
    ra.push({
      ...p,
      nguon: p.mcp ? "mcp" : p.goi ? "goi" : "tu_tao",
      tom_tat: p.mo_ta,
      dong_phu: (PLUGIN_LOAI[p.loai]?.nhan || p.loai)
        + (p.tham_so.length ? ` · tham số: ${p.tham_so.join(", ")}` : "")
        + ` · gọi 7 ngày: ${p.so_lan_7_ngay || 0}`
        + (p.so_loi_7_ngay ? ` (${p.so_loi_7_ngay} lỗi)` : ""),
    });
  }
  return ra;
}

function locKyNang(nguon) {
  state.locKyNang = nguon;
  for (const c of document.querySelectorAll("#kynang-loc .chip")) {
    c.classList.toggle("is-on", c.dataset.locNguon === nguon);
  }
  const map = { "viet-san": "viet_san", "tu-tao": "tu_tao", goi: "goi", mcp: "mcp" };
  for (const r of document.querySelectorAll("#kynang-tatca .row")) {
    r.hidden = nguon !== "tat-ca" && r.dataset.nguon !== map[nguon];
  }
}

async function loadKyNang() {
  khoiTaoFormPlugin();
  khoiTaoThemKyNang();
  napNhomTaiLieuPlugin();
  const d = await api("/ky-nang");
  const tat = d.co_san.filter((k) => !k.bat).length;
  $("#c-kynang").textContent = tat ? `${tat} tắt` : "";

  const tat_ca = gopKyNang(d);
  $("#kynang-tatca").innerHTML = tat_ca.map(veDongKyNang).join("");
  /* Trần 12 đếm CHUNG plugin rời, công cụ của gói và công cụ MCP. Ba danh
   * sách rời thì không chỗ nào hiện được tổng, và người vận hành chỉ biết
   * mình chạm trần đúng lúc bị từ chối. */
  $("#kynang-dem").textContent =
    `${tat_ca.length} kỹ năng · ${d.plugin.length}/${d.plugin_toi_da} suất cắm thêm đã dùng`;
  locKyNang(state.locKyNang || "tat-ca");

  try {
    await loadGoiKyNang();
  } catch (err) {
    // Lỗi của kho gói không được lan sang vòng làm mới 6 giây, và panel
    // phải NÓI là không tải được — "Chưa có gói nào." khi CSDL hỏng là xanh giả.
    $("#goi-ds").innerHTML = `<p class="empty">Không tải được gói kỹ năng: ${esc(err.message)}</p>`;
  }

  // Cùng lý do với gói: máy chủ MCP đọc riêng một bảng
  // (`mcp_may_chu`), lỗi ở đó (vault chưa cấu hình, cột thiếu) không được
  // làm chết cả màn Kỹ năng, và panel phải NÓI ra thay vì im lặng hiện
  // "Chưa có máy chủ MCP nào." — trông giống chưa từng ai nối, khác hẳn
  // sự thật là đã nối nhưng đang đọc lỗi.
  try {
    await loadMcp();
  } catch (err) {
    $("#mcp-ds").innerHTML = `<p class="empty">Không tải được máy chủ MCP: ${esc(err.message)}</p>`;
  }
}

function khoiTaoThemKyNang() {
  const hop = $("#them-chon");
  if (!hop || hop.dataset.daKhoiTao) return;
  hop.dataset.daKhoiTao = "1";
  doiCachThem("bang");
  hop.addEventListener("click", (e) => {
    const b = e.target.closest("[data-them]");
    if (b) doiCachThem(b.dataset.them);
  });
  $("#kynang-loc").addEventListener("click", (e) => {
    const b = e.target.closest("[data-loc-nguon]");
    if (b) locKyNang(b.dataset.locNguon);
  });
}

document.addEventListener("click", async (e) => {
  const bt = e.target.closest("[data-kynang]");
  if (bt) {
    const bat = bt.dataset.bat === "1";
    /* Xác nhận CHỈ khi tắt, không hỏi khi bật. Hỏi cả hai chiều thì hộp
     * thoại thành thói quen bấm OK, và lúc đó nó không còn chặn gì. */
    if (!bat && !confirm(
      `Tắt "${bt.dataset.kynang}"?\n\nAgent sẽ chuyển hội thoại cho người ` +
      `mỗi khi cần dùng kỹ năng này.`)) return;
    try {
      await api("/ky-nang/bat-tat", {
        method: "POST",
        body: JSON.stringify({ ten: bt.dataset.kynang, bat }),
      });
      await loadKyNang();
    } catch (err) { toast(err.message, true); }
    return;
  }
  const bk = e.target.closest("[data-them-khoa]");
  if (bk) {
    /* Bấm một khoá hay trượt là mở luôn form sửa với dòng ấy điền sẵn.
     * Nếu chỉ hiện danh sách thì người vận hành phải tự nhớ rồi tự gõ lại,
     * và bảng vẫn không lớn lên — đúng chỗ vòng cải thiện đứt. */
    try {
      const d = await api("/ky-nang");
      const p = d.plugin.find((x) => x.ten === bk.dataset.themVao);
      if (!p || !p.ban_mo_ta) { toast("Công cụ này sửa trong gói của nó", true); return; }
      napPluginVaoForm(p.ten, p.ban_mo_ta);
      const tr = themDongBang(bk.dataset.themKhoa, "");
      tr.querySelector(".plugin-bang__gia").focus();
      toast(`Điền câu trả lời cho "${bk.dataset.themKhoa}" rồi bấm Lưu và bật`);
    } catch (err) { toast(err.message, true); }
    return;
  }
  const bl = e.target.closest("[data-plugin-lichsu]");
  if (bl) {
    const ten = bl.dataset.pluginLichsu;
    try {
      const ds = await api(`/ky-nang/plugin/${encodeURIComponent(ten)}/lich-su`);
      /* Vẽ ngay dưới ô kết quả của form, không mở hộp thoại: người đang so
       * bản cũ với bản đang chạy cần nhìn thấy cả hai. */
      $("#plugin-ketqua").innerHTML = ds.length
        ? `<p class="panel__note">Bản cũ của <b>${esc(ten)}</b> — khôi phục sẽ
             ghi đè bản đang chạy, và bản đang chạy vào lịch sử.</p>`
          + ds.map((x) => `<div class="row">
              <span class="row__flag row__flag--spend"></span>
              <span class="row__body">
                <span class="row__title">${esc(new Date(x.thay_luc).toLocaleString("vi-VN"))}</span>
                <span class="row__sub">người sửa: ${esc(x.thay_boi)}</span>
              </span>
              <span class="row__side"><button type="button" class="btn btn--sm"
                data-plugin-khoiphuc="${esc(ten)}" data-id="${esc(String(x.id))}"
                >Khôi phục</button></span>
            </div>`).join("")
        : `<p class="empty">${esc(ten)} chưa từng được sửa lần nào.</p>`;
    } catch (err) { toast(err.message, true); }
    return;
  }
  const bkp = e.target.closest("[data-plugin-khoiphuc]");
  if (bkp) {
    const ten = bkp.dataset.pluginKhoiphuc;
    if (!confirm(`Khôi phục "${ten}" về bản này? Bản đang chạy sẽ vào lịch sử.`)) return;
    try {
      await api(`/ky-nang/plugin/${encodeURIComponent(ten)}/khoi-phuc/${encodeURIComponent(bkp.dataset.id)}`,
                { method: "POST" });
      $("#plugin-ketqua").innerHTML = "";
      toast(`Đã khôi phục "${ten}"`);
      await loadKyNang();
    } catch (err) { toast(err.message, true); }
    return;
  }
  const bs = e.target.closest("[data-plugin-sua]");
  if (bs) {
    /* Đọc lại từ máy chủ chứ không giữ bản mô tả trong DOM: người khác có
     * thể vừa sửa chính plugin này, và nạp bản cũ vào form rồi bấm Lưu là
     * âm thầm quay ngược thay đổi của họ. */
    try {
      const d = await api("/ky-nang");
      const p = d.plugin.find((x) => x.ten === bs.dataset.pluginSua);
      if (!p || !p.ban_mo_ta) { toast("Công cụ này sửa trong gói của nó", true); return; }
      napPluginVaoForm(p.ten, p.ban_mo_ta);
      toast(`Đang sửa "${p.ten}" — bấm Lưu và bật để ghi đè`);
    } catch (err) { toast(err.message, true); }
    return;
  }
  const bx = e.target.closest("[data-plugin-xoa]");
  if (bx) {
    if (!confirm(`Xoá hẳn plugin "${bx.dataset.pluginXoa}"?`)) return;
    try {
      await api("/ky-nang/plugin/" + encodeURIComponent(bx.dataset.pluginXoa),
                { method: "DELETE" });
      toast("Đã xoá");
      await loadKyNang();
    } catch (err) { toast(err.message, true); }
  }
});

/* ---------------- gói kỹ năng ---------------- */
async function loadGoiKyNang() {
  const d = await api("/goi-ky-nang");
  $("#goi-ds").innerHTML = d.goi.length ? d.goi.map((g) => `<div class="row">
      <span class="row__flag ${g.bat ? "row__flag--auto" : "row__flag--halt"}"></span>
      <span class="row__body">
        <span class="row__title">${esc(g.ten)} <b class="pill">v${esc(g.phien_ban)}</b>${g.bat ? "" : ' <b class="pill pill--halt">tắt</b>'}</span>
        <span class="row__sub">${esc(g.mo_ta)}</span>
        <span class="row__sub">${g.so_cong_cu} công cụ · ${g.so_tai_lieu} tài liệu · gọi 7 ngày: ${g.so_lan_7_ngay}${g.so_loi_7_ngay ? " (" + g.so_loi_7_ngay + " lỗi)" : ""} · từ khoá: ${esc((g.tu_khoa || []).join(", "))}</span>
        <span class="row__sub" data-goi-lichsu-o="${esc(g.ten)}"></span>
      </span>
      <span class="row__side">
        <button type="button" class="btn btn--sm" data-goi-battat="${esc(g.ten)}" data-bat="${g.bat ? "0" : "1"}">${g.bat ? "Tắt" : "Bật"}</button>
        <button type="button" class="btn btn--sm" data-goi-xuat="${esc(g.ten)}">Xuất</button>
        <button type="button" class="btn btn--sm" data-goi-lichsu="${esc(g.ten)}">Lịch sử</button>
        <button type="button" class="btn btn--sm btn--halt" data-goi-xoa="${esc(g.ten)}">Xoá</button>
      </span>
    </div>`).join("") : `<p class="empty">Chưa có gói nào. Tối đa ${d.goi_toi_da}. Mẫu: data/goi-ky-nang/tu-van-da-nhay-cam.example.json</p>`;
}

function docFormGoi() {
  const f = $("#goiform");
  const tep = $("#goi-tep").files[0];
  const chu = f.querySelector("[name=json]").value.trim();
  return { tep, chu };
}

async function caiGoiKyNang(chiKiem) {
  const { tep, chu } = docFormGoi();
  const hop = $("#goi-ketqua");
  try {
    /* Ưu tiên rõ ràng: đã chọn tệp thì TỆP thắng ô dán. Bản trước, nút Kiểm
     * bỏ qua tệp và lặng lẽ kiểm nội dung còn sót trong ô dán — người dùng
     * thấy "Hợp lệ" cho một gói KHÁC gói họ vừa chọn, rồi bấm Cài. */
    if (tep && !chiKiem) {
      // Tệp đi bằng FormData như gửi tệp trong hộp thư — KHÔNG đặt Content-Type,
      // trình duyệt tự thêm boundary.
      const fd = new FormData(); fd.append("tep", tep);
      const res = await fetch("/api" + "/goi-ky-nang/tep", { method: "POST", body: fd, credentials: "same-origin" });
      const d = await res.json();
      if (!res.ok) throw new Error(typeof d.detail === "string" ? d.detail : JSON.stringify(d.detail));
      hop.innerHTML = `<p class="empty">Đã cài ${esc(d.ten)} v${esc(d.phien_ban)}.</p>`;
      toast("Đã cài và bật gói");
      await loadKyNang();
      return;
    }
    let tho;
    if (tep) {
      /* Nút Kiểm không được ghi gì, nên nó đọc tệp NGAY TRONG TRÌNH DUYỆT và
       * gửi JSON tới /kiem — không có endpoint kiểm-từ-tệp ở máy chủ. Với
       * .zip thì phải giải nén, mà bộ giải nén (goi.tu_zip) chỉ nằm trên
       * đường Cài; nói thẳng ra thay vì im lặng kiểm nhầm ô dán. */
      if (/\.zip$/i.test(tep.name)) {
        toast("Kiểm chỉ nhận .json; tệp .zip bấm Cài (máy chủ kiểm trước khi ghi)", true);
        return;
      }
      try { tho = JSON.parse(await tep.text()); }
      catch (e) { toast("Tệp không phải JSON hợp lệ: " + e.message, true); return; }
    } else {
      if (!chu) { toast("Dán JSON của gói hoặc chọn tệp", true); return; }
      try { tho = JSON.parse(chu); } catch (e) { toast("JSON không hợp lệ: " + e.message, true); return; }
    }
    const d = await api(chiKiem ? "/goi-ky-nang/kiem" : "/goi-ky-nang", { method: "POST", body: JSON.stringify(tho) });
    if (chiKiem) {
      hop.innerHTML = d.hop_le
        ? `<p class="empty">Hợp lệ: ${esc(d.tom_tat.ten)} v${esc(d.tom_tat.phien_ban)} · ${d.tom_tat.so_cong_cu} công cụ · ${d.tom_tat.so_tai_lieu} tài liệu · từ khoá ${esc(d.tom_tat.tu_khoa.join(", "))}</p>`
        : `<p class="empty">Không hợp lệ: ${esc(d.loi)}</p>`;
      return;
    }
    hop.innerHTML = `<p class="empty">Đã cài ${esc(d.ten)} v${esc(d.phien_ban)}.</p>`;
    toast("Đã cài và bật gói");
    await loadKyNang();
  } catch (e) { toast(e.message, true); }
}

$("#goi-kiem")?.addEventListener("click", () => caiGoiKyNang(true));
$("#goi-cai")?.addEventListener("click", () => caiGoiKyNang(false));
document.addEventListener("click", async (e) => {
  const bt = e.target.closest("[data-goi-battat]");
  if (bt) {
    try { await api(`/goi-ky-nang/${encodeURIComponent(bt.dataset.goiBattat)}/bat-tat`, { method: "POST", body: JSON.stringify({ bat: bt.dataset.bat === "1" }) }); await loadKyNang(); }
    catch (err) { toast(err.message, true); }
    return;
  }
  const bx = e.target.closest("[data-goi-xoa]");
  if (bx) {
    if (!confirm(`Xoá gói "${bx.dataset.goiXoa}"? Lịch sử phiên bản vẫn giữ.`)) return;
    try { await api(`/goi-ky-nang/${encodeURIComponent(bx.dataset.goiXoa)}`, { method: "DELETE" }); await loadKyNang(); }
    catch (err) { toast(err.message, true); }
    return;
  }
  const bxu = e.target.closest("[data-goi-xuat]");
  if (bxu) { window.open(`/api/goi-ky-nang/${encodeURIComponent(bxu.dataset.goiXuat)}/xuat`, "_blank"); return; }
  const bl = e.target.closest("[data-goi-lichsu]");
  if (bl) {
    try {
      const ds = await api(`/goi-ky-nang/${encodeURIComponent(bl.dataset.goiLichsu)}/lich-su`);
      const o = document.querySelector(`[data-goi-lichsu-o="${CSS.escape(bl.dataset.goiLichsu)}"]`);
      o.innerHTML = ds.length ? ds.map((h) => `v${esc(h.phien_ban)} (${esc(h.thay_boi)}) <button type="button" class="btn btn--sm" data-goi-khoiphuc="${esc(bl.dataset.goiLichsu)}" data-id="${h.id}">Khôi phục</button>`).join(" · ") : "Chưa có bản cũ.";
    } catch (err) { toast(err.message, true); }
    return;
  }
  const bk = e.target.closest("[data-goi-khoiphuc]");
  if (bk) {
    try { await api(`/goi-ky-nang/${encodeURIComponent(bk.dataset.goiKhoiphuc)}/khoi-phuc/${encodeURIComponent(bkp.dataset.id)}`, { method: "POST" }); toast("Đã khôi phục"); await loadKyNang(); }
    catch (err) { toast(err.message, true); }
  }
});

/* ---------------- máy chủ MCP ---------------- */

// Hai huy hiệu dùng chung cho cả bảng máy chủ và ô Kiểm — một chỗ đổi màu,
// không phải sửa ở hai nơi mỗi khi luật ĐỌC/GHI đổi.
const MCP_PILL_DOC = '<b class="pill">ĐỌC</b>';
const MCP_PILL_GHI = '<b class="pill pill--halt">GHI</b>';

function moTaCat120(s) {
  const t = String(s || "");
  return t.length > 120 ? t.slice(0, 120) + "…" : t;
}

async function loadMcp() {
  const d = await api("/mcp");
  $("#mcp-ds").innerHTML = d.may_chu.length ? d.may_chu.map((m) => {
    const sk = m.suc_khoe || {};
    const dongBo = sk.ok === true
      ? '<b class="pill">đồng bộ ok</b>'
      : sk.ok === false
      ? `<b class="pill pill--halt">lỗi đồng bộ${sk.loi ? ": " + esc(sk.loi) : ""}</b>`
      : "";
    const luc = sk.luc ? ` · lúc ${clock(sk.luc)}` : "";
    const bo = (sk.bo || []).length
      ? `<span class="row__sub row__sub--truot">Công cụ bị bỏ: ${
          sk.bo.map((b) => `${esc(b.ten)} (${esc(b.ly_do)})`).join(" · ")
        }</span>`
      : "";
    // Hàng máy chủ + hàng công cụ đi PHẲNG trong cùng một `#mcp-ds`, không
    // lồng `<div>` bên trong `<span class="row__body">` — lồng khối vào
    // trong phần tử dòng là HTML sai kiểu, trình duyệt tự "sửa" bằng cách
    // đẩy nó ra ngoài luồng .row, và lưới `.row { grid-template-columns }`
    // vỡ bố cục ngay từ hàng công cụ đầu tiên. Mỗi hàng công cụ tự nêu tên
    // máy chủ để không cần khối bao ngoài mà vẫn biết nó thuộc máy nào.
    const congCu = (m.cong_cu || []).map((c) => {
      const badge = c.ghi ? MCP_PILL_GHI : MCP_PILL_DOC;
      const goi7 = c.so_lan_7_ngay != null
        ? ` · gọi 7 ngày: ${c.so_lan_7_ngay}${c.so_loi_7_ngay ? " (" + c.so_loi_7_ngay + " lỗi)" : ""}`
        : "";
      const choPhepGhi = c.ghi ? `
          <label class="hint"><input type="checkbox" data-mcp-ghi
            data-may-chu="${esc(m.ten)}" data-ten="${esc(c.ten)}"
            ${c.ghi_cho_phep ? "checked" : ""}> cho phép ghi ngoài phòng thử</label>
          <span class="row__sub row__sub--truot">Bật rồi công cụ này SỬA được dữ liệu thật, không chỉ đọc.</span>`
        : "";
      return `<div class="row">
        <span class="row__flag ${c.bat ? "row__flag--auto" : "row__flag--halt"}"></span>
        <span class="row__body">
          <span class="row__title">${esc(m.nhan)} · ${esc(c.ten)} ${badge}</span>
          <span class="row__sub">${esc(moTaCat120(c.mo_ta))}${goi7}</span>
          ${choPhepGhi}
        </span>
        <span class="row__side">
          <label class="hint"><input type="checkbox" data-mcp-cc
            data-may-chu="${esc(m.ten)}" data-ten="${esc(c.ten)}"
            ${c.bat ? "checked" : ""}> bật</label>
        </span>
      </div>`;
    }).join("");
    return `<div class="row">
      <span class="row__flag ${m.bat ? "row__flag--auto" : "row__flag--halt"}"></span>
      <span class="row__body">
        <span class="row__title">${esc(m.nhan)}${m.bat ? "" : ' <b class="pill pill--halt">tắt</b>'} ${dongBo}</span>
        <span class="row__sub">${esc(m.host)} · ${m.so_bat || 0}/${m.so_cong_cu || 0} công cụ bật${luc}</span>
        ${bo}
      </span>
      <span class="row__side">
        <button type="button" class="btn btn--sm" data-mcp-dongbo="${esc(m.ten)}">Đồng bộ</button>
        <button type="button" class="btn btn--sm ${m.bat ? "btn--halt" : ""}"
          data-mcp-battat="${esc(m.ten)}" data-bat="${m.bat ? "0" : "1"}">${m.bat ? "Tắt" : "Bật"}</button>
        <button type="button" class="btn btn--sm btn--halt" data-mcp-xoa="${esc(m.ten)}">Xoá</button>
      </span>
    </div>${congCu}`;
  }).join("") : `<p class="empty">Chưa có máy chủ MCP nào. Tối đa ${d.may_chu_toi_da}.</p>`;
}

// Đọc form Nối máy chủ MCP. Trả về `null` (và tự toast lỗi) khi một dòng
// header không có dấu ":" — không ném exception ở đây vì lỗi này KHÔNG
// phải lỗi máy chủ, hỏi lại người gõ trước khi tốn một lượt gọi API.
function docFormMcp() {
  const f = $("#mcpform");
  const fd = new FormData(f);
  const ten = String(fd.get("ten") || "").trim();
  const nhan = String(fd.get("nhan") || "").trim();
  const dia_chi = String(fd.get("dia_chi") || "").trim();
  const headers = {};
  for (const dong_tho of String(fd.get("headers") || "").split("\n")) {
    const dong = dong_tho.trim();
    if (!dong) continue;
    const i = dong.indexOf(":");
    if (i < 0) {
      toast(`Dòng header không có dấu ":": "${dong}"`, true);
      return null;
    }
    headers[dong.slice(0, i).trim()] = dong.slice(i + 1).trim();
  }
  return { ten, nhan, dia_chi, headers: Object.keys(headers).length ? headers : null };
}

async function kiemMcp() {
  const dl = docFormMcp();
  if (!dl) return;
  if (!dl.dia_chi) { toast("Điền địa chỉ trước khi Kiểm", true); return; }
  const hop = $("#mcp-ketqua");
  try {
    const d = await api("/mcp/kiem", {
      method: "POST", body: JSON.stringify({ dia_chi: dl.dia_chi, headers: dl.headers }),
    });
    if (!d.ok) { hop.innerHTML = `<p class="empty">Không nối được: ${esc(d.loi)}</p>`; return; }
    hop.innerHTML = (d.cong_cu || []).map((c) => c.ly_do_bo
      ? `<div class="row"><span class="row__flag row__flag--halt"></span>
          <span class="row__body"><span class="row__title">${esc(c.ten)}</span>
          <span class="row__sub row__sub--truot">Bị bỏ: ${esc(c.ly_do_bo)}</span></span></div>`
      : `<div class="row"><span class="row__flag row__flag--auto"></span>
          <span class="row__body"><span class="row__title">${esc(c.ten)} ${c.ghi_goi_y ? MCP_PILL_GHI : MCP_PILL_DOC}</span>
          <span class="row__sub">${esc(moTaCat120(c.mo_ta))}</span></span></div>`
    ).join("") || '<p class="empty">Máy chủ không có công cụ nào.</p>';
  } catch (e) { toast(e.message, true); }
}

async function themMcp() {
  const dl = docFormMcp();
  if (!dl) return;
  if (!dl.ten || !dl.nhan || !dl.dia_chi) { toast("Điền đủ tên, nhãn và địa chỉ", true); return; }
  try {
    const d = await api("/mcp", {
      method: "POST",
      body: JSON.stringify({ ten: dl.ten, nhan: dl.nhan, dia_chi: dl.dia_chi, headers: dl.headers }),
    });
    /* 201 KHÔNG có nghĩa là đã nối được. Máy chủ vẫn được tạo khi lần đồng
     * bộ đầu hỏng — cố ý, để một lần mạng chập không làm mất bản ghi và bí
     * mật vừa mã hoá. Nhưng báo "Đã nối" cho một máy chủ chưa hề nối được
     * là người vận hành bỏ đi làm việc khác, còn agent thì thiếu công cụ:
     * sai địa chỉ, sai header và DNS hỏng đều trông y hệt một máy chủ thật
     * không có công cụ nào. Nói ra, kèm việc phải làm tiếp. */
    if (!d.ok) {
      $("#mcp-ketqua").innerHTML = `<p class="empty">Đã tạo "${esc(d.ten)}" nhưng chưa nối được: ${
        esc(d.loi || "không rõ lý do")} — sửa địa chỉ/header rồi bấm Đồng bộ.</p>`;
      toast(`Đã tạo "${d.ten}" nhưng chưa nối được máy chủ MCP`, true);
    } else {
      $("#mcp-ketqua").innerHTML = `<p class="empty">Đã nối "${esc(d.ten)}": ${d.so_bat}/${d.so_cong_cu} công cụ bật${
        d.so_bo ? ", " + d.so_bo + " bị bỏ" : ""}.</p>`;
      toast(`Đã nối máy chủ MCP "${d.ten}"`);
    }
    $("#mcpform").reset();
    mcpTenGoTay = false;
    await loadKyNang();
  } catch (e) { toast(e.message, true); }
}

/* Gợi ý ô Tên từ ô Nhãn (spec §5.5). Dùng lại `sinhMaPlugin` — cùng một
 * phép bỏ dấu, cùng một luật "luôn ra mã hợp lệ" — rồi cắt về 20 ký tự cho
 * khớp `_TEN_MAY_CHU_RE` ở máy chủ, vốn chặt hơn tên plugin (40).
 *
 * VÌ SAO PHẢI CÓ. Ô Tên đòi chữ thường không dấu, còn người vận hành nghĩ
 * bằng tiếng Việt có dấu; không gợi ý thì lỗi "tên không hợp lệ" xuất hiện
 * sau khi đã gõ xong cả form, ở đúng ô mà máy tự điền được. */
function sinhMaMcp(nhan) {
  return sinhMaPlugin(nhan).slice(0, 20).replace(/_+$/g, "");
}

/* Người đã tự gõ vào ô Tên thì THÔI gợi ý — đè lên chữ người đang gõ là
 * kiểu hỏng khó chịu nhất của mọi ô tự điền. Cờ được đặt lại khi form reset
 * (xem `themMcp`), vì form trống là một lần nhập mới. */
let mcpTenGoTay = false;

$("#mcpform")?.addEventListener("input", (e) => {
  const f = $("#mcpform");
  if (e.target === f.elements.ten) {
    mcpTenGoTay = String(f.elements.ten.value).trim() !== "";
    return;
  }
  if (e.target === f.elements.nhan && !mcpTenGoTay) {
    f.elements.ten.value = sinhMaMcp(f.elements.nhan.value);
  }
});

$("#mcp-kiem")?.addEventListener("click", kiemMcp);
$("#mcp-them")?.addEventListener("click", themMcp);

document.addEventListener("click", async (e) => {
  const bd = e.target.closest("[data-mcp-dongbo]");
  if (bd) {
    try {
      await api(`/mcp/${encodeURIComponent(bd.dataset.mcpDongbo)}/dong-bo`, { method: "POST" });
      toast("Đã đồng bộ với máy chủ MCP.");
      await loadKyNang();
    } catch (err) { toast(err.message, true); }
    return;
  }
  const bt = e.target.closest("[data-mcp-battat]");
  if (bt) {
    try {
      await api(`/mcp/${encodeURIComponent(bt.dataset.mcpBattat)}/bat-tat`, {
        method: "POST", body: JSON.stringify({ bat: bt.dataset.bat === "1" }),
      });
      await loadKyNang();
    } catch (err) { toast(err.message, true); }
    return;
  }
  const bx = e.target.closest("[data-mcp-xoa]");
  if (bx) {
    if (!confirm(`Xoá hẳn máy chủ MCP "${bx.dataset.mcpXoa}"? Mọi công cụ của nó cũng mất theo.`)) return;
    try {
      await api(`/mcp/${encodeURIComponent(bx.dataset.mcpXoa)}`, { method: "DELETE" });
      toast("Đã xoá máy chủ MCP.");
      await loadKyNang();
    } catch (err) { toast(err.message, true); }
  }
});

document.addEventListener("change", async (e) => {
  const cc = e.target.closest("[data-mcp-cc]");
  if (cc) {
    try {
      await api(`/mcp/${encodeURIComponent(cc.dataset.mayChu)}/cong-cu/${encodeURIComponent(cc.dataset.ten)}`, {
        method: "POST", body: JSON.stringify({ bat: cc.checked }),
      });
      await loadKyNang();
    } catch (err) { toast(err.message, true); cc.checked = !cc.checked; }
    return;
  }
  const gh = e.target.closest("[data-mcp-ghi]");
  if (gh) {
    try {
      await api(`/mcp/${encodeURIComponent(gh.dataset.mayChu)}/cong-cu/${encodeURIComponent(gh.dataset.ten)}`, {
        method: "POST", body: JSON.stringify({ ghi_cho_phep: gh.checked }),
      });
      await loadKyNang();
    } catch (err) { toast(err.message, true); gh.checked = !gh.checked; }
  }
});

/* ---------------- ứng dụng nhúng (tích hợp) ---------------- */

async function loadTichHop() {
  const d = await api("/tich-hop/ung-dung");
  const ve = (a) => `<div class="row">
      <span class="row__flag ${a.xoa_duoc ? "row__flag--auto" : ""}"></span>
      <span class="row__body">
        <span class="row__title">${esc(a.nhan)}
          ${a.xoa_duoc ? "" : '<b class="pill">viết sẵn</b>'}</span>
        <span class="row__sub">${esc(a.dia_chi)}</span>
      </span>
      <span class="row__side">
        <a class="btn btn--sm" href="/tich-hop/${encodeURIComponent(a.ten)}/"
           target="_blank" rel="noopener">Mở</a>
        ${a.xoa_duoc
          ? `<button type="button" class="btn btn--sm btn--halt"
               data-tichhop-xoa="${esc(a.ten)}">Xoá</button>`
          : ""}
      </span>
    </div>`;
  $("#tichhop-ds").innerHTML =
    d.mac_dinh.map(ve).join("") + d.tu_them.map(ve).join("");
}

/* Đọc form một chỗ duy nhất, dùng chung cho "Thử" và "Lưu".
 * Hai đường đọc form theo hai cách là thử một thứ rồi lưu một thứ khác, và
 * người vận hành không có cách nào biết. */
function docFormTichHop() {
  const f = $("#tichhopform");
  const g = (n) => (f.elements[n]?.value || "").trim();
  return { ten: g("ten"), nhan: g("nhan") || g("ten"), dia_chi: g("dia_chi") };
}

$("#tichhop-thu")?.addEventListener("click", async () => {
  const hop = $("#tichhop-ketqua");
  try {
    const r = await api("/tich-hop/ung-dung/thu", {
      method: "POST",
      body: JSON.stringify(docFormTichHop()),
    });
    hop.innerHTML = r.noi_duoc
      ? `<p class="empty">Nối được ${esc(r.dia_chi)} — HTTP ${r.ma}.</p>`
      : `<p class="empty">Không nối được ${esc(r.dia_chi)}: ${esc(r.ly_do)}</p>`;
  } catch (e) {
    hop.innerHTML = `<p class="empty">${esc(e.message)}</p>`;
    toast(e.message, true);
  }
});

$("#tichhopform")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/tich-hop/ung-dung", {
      method: "POST",
      body: JSON.stringify(docFormTichHop()),
    });
    e.target.reset();
    $("#tichhop-ketqua").innerHTML = "";
    toast("Đã thêm ứng dụng nhúng");
    await loadTichHop();
  } catch (err) {
    toast(err.message, true);
  }
});

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-tichhop-xoa]");
  if (!b) return;
  if (!confirm(`Gỡ ứng dụng "${b.dataset.tichhopXoa}" khỏi dashboard?`)) return;
  try {
    await api("/tich-hop/ung-dung/" + encodeURIComponent(b.dataset.tichhopXoa),
              { method: "DELETE" });
    toast("Đã gỡ");
    await loadTichHop();
  } catch (err) { toast(err.message, true); }
});

/* ---------------- cấu hình agent ---------------- */

/* Ô nhập dựng theo `kieu` do máy chủ khai, không đoán từ giá trị.
 * Đoán từ giá trị thì `confidence_floor = 1` (số nguyên) sẽ ra ô checkbox,
 * và người vận hành mất luôn thanh trượt. */
function oNhapCauHinh(m) {
  const id = `ch-${m.khoa}`;
  // `aria-label`: nhãn của ô nằm ở cột trái cùng dòng, không phải <label>
  // bọc ô — trình đọc màn hình và bộ kiểm tự động thấy một ô không tên.
  if (m.kieu === "bool") {
    return `<label class="switch"><input type="checkbox" id="${id}" aria-label="${esc(m.nhan)}"
      data-ch="${m.khoa}" data-kieu="bool" ${m.gia_tri ? "checked" : ""}>
      <span>${m.gia_tri ? "đang bật" : "đang tắt"}</span></label>`;
  }
  if (m.kieu === "chon") {
    return `<select id="${id}" aria-label="${esc(m.nhan)}" data-ch="${m.khoa}" data-kieu="chon">${
      m.chon.map((c) => `<option value="${esc(c)}"${
        c === m.gia_tri ? " selected" : ""}>${esc(c)}</option>`).join("")
    }</select>`;
  }
  return `<input type="number" id="${id}" aria-label="${esc(m.nhan)}" data-ch="${m.khoa}" data-kieu="so"
    min="${m.min}" max="${m.max}" step="${m.buoc}" value="${m.gia_tri}">
    ${m.don_vi ? `<span class="row__sub">${esc(m.don_vi)}</span>` : ""}`;
}

/* `giuDangGo`: vòng làm mới 6 giây gọi hàm này với mặc định (giữ). Ô số
 * gửi đi ở sự kiện `change` — tức khi rời ô — nên giữa lúc gõ "0.7" và lúc
 * rời ô, một nhịp làm mới trả ô về giá trị cũ: người ta gõ xong, bấm ra
 * ngoài, và thứ được lưu là con số họ KHÔNG gõ.
 *
 * Sau khi lưu (hoặc lưu hỏng) thì gọi với `false`: lúc đó thứ phải hiện là
 * thứ máy chủ đang chạy, không phải thứ người ta vừa gõ mà bị từ chối. */
const KHOA_CO_KHOI_RIENG = new Set(["enabled", "mode"]);

async function loadCauHinh(giuDangGo = true) {
  const d = await api("/cau-hinh");
  const lech = d.muc.filter((m) => m.lech_mac_dinh).length;
  $("#c-cauhinh").textContent = lech ? `${lech} lệch` : "";

  const oGoc = $("#cauhinh-ds");
  const dangGo = giuDangGo ? _luuDangGo(oGoc) : null;
  /* Công tắc AI và chế độ tự hành nằm ở tab Ủy quyền (#aiTrangThai).
     Vẽ chúng ở đây nữa là hai công tắc cho cùng một cờ trên một màn. */
  oGoc.innerHTML = d.muc.filter((m) => !KHOA_CO_KHOI_RIENG.has(m.khoa)).map((m) => `<div class="row">
      <span class="row__flag ${m.lech_mac_dinh ? "row__flag--halt" : "row__flag--auto"}"></span>
      <span class="row__body">
        <span class="row__title">${esc(m.nhan)}
          ${m.lech_mac_dinh
            ? `<b class="pill">khác mặc định (${esc(String(m.mac_dinh))})</b>`
            : ""}</span>
        <span class="row__sub">${esc(m.y_nghia)}</span>
        <span class="row__sub"><em>Lưu ý:</em> ${esc(m.tat_thi)}</span>
      </span>
      <span class="row__side">${oNhapCauHinh(m)}</span>
    </div>`).join("");
  if (dangGo) _traDangGo(oGoc, dangGo);

  await loadLichSuCauHinh();
}

/* JSON thô trong nhật ký là thứ LẬP TRÌNH VIÊN đọc được, không phải người
 * trực ca. `{"mode":"auto","enabled":"True","zalo_account_id":null,...}` dài
 * 200 ký tự và chôn mất thứ duy nhất đáng nhìn: cái gì vừa đổi.
 *
 * Chỉ hiện những khoá NGƯỜI chỉnh được, bỏ phần còn lại. */
const NHAN_CAU_HINH = {
  enabled: "AI xử lý hội thoại",
  mode: "Chế độ tự hành",
  confidence_floor: "Ngưỡng tin cậy",
  max_cost_per_conversation: "Trần mỗi hội thoại",
  tran_chi_phi_ngay_usd: "Trần mỗi ngày",
};

function doiThayCauHinh(ct) {
  if (!ct || typeof ct !== "object") return "đặt lại về mặc định";
  const phan = Object.entries(NHAN_CAU_HINH)
    .filter(([k]) => ct[k] !== undefined && ct[k] !== null)
    .map(([k, nhan]) => `${nhan} = ${ct[k]}`);
  return phan.length ? phan.join(" · ") : "đặt lại về mặc định";
}

async function loadLichSuCauHinh() {
  const ls = await api("/cau-hinh/lich-su?limit=12");
  $("#cauhinh-lichsu").innerHTML = ls.length
    /* `.row` là lưới `3px minmax(0,1fr) auto`. Cột đầu LÀ dải màu — thiếu
       `.row__flag` thì `.row__body` rơi vào cột 3px và nội dung biến mất
       hoàn toàn. Nhìn ra là một danh sách toàn dòng trống. */
    ? ls.map((x) => `<div class="row">
        <span class="row__flag row__flag--auto"></span>
        <span class="row__body">
          <span class="row__title">${esc(x.boi || "?")}</span>
          <span class="row__sub">${esc(doiThayCauHinh(x.chi_tiet))}</span>
        </span>
        <span class="row__side"><span class="row__time">${clock(x.luc)}</span></span>
      </div>`).join("")
    : '<p class="empty">Chưa có thay đổi nào được ghi.</p>';
}

/* Gửi ngay khi đổi, không có nút Lưu riêng.
 * Nút Lưu riêng nghĩa là có một trạng thái "đã sửa nhưng chưa lưu" hiện
 * trên màn hình — và người vận hành đóng tab ở đúng trạng thái đó sẽ tin
 * là mình đã đổi. Gửi ngay thì thứ nhìn thấy luôn là thứ đang chạy. */
document.addEventListener("change", async (e) => {
  const el = e.target.closest("[data-ch]");
  if (!el) return;
  const kieu = el.dataset.kieu;
  const gt = kieu === "bool" ? el.checked
           : kieu === "so" ? Number(el.value)
           : el.value;
  try {
    await api("/runtime", {
      method: "POST",
      body: JSON.stringify({ [el.dataset.ch]: gt }),
    });
    toast("Đã lưu — có hiệu lực từ tin nhắn kế tiếp");
    await loadCauHinh(false);
  } catch (err) {
    toast(err.message, true);
    await loadCauHinh(false);
  }
});

$("#cauhinh-macdinh")?.addEventListener("click", async () => {
  if (!confirm("Quay về mặc định trong .env?\n\nMọi thiết lập đã lưu sẽ bị xoá."))
    return;
  try {
    await api("/cau-hinh/mac-dinh", { method: "POST" });
    toast("Đã quay về mặc định");
    await loadCauHinh(false);
  } catch (err) { toast(err.message, true); }
});


/* ---------------- phòng thử agent ---------------- */
// Phiên sống ở máy chủ (RAM); ở đây chỉ giữ id, lượt đã hiện và kỳ vọng
// của câu gợi ý vừa bấm. KHÔNG đưa vào vòng refresh() 6 giây: mỗi lượt
// là một lời gọi model, và người dùng cần đọc kết quả yên ổn.
state.phongThu = { phien: null, luot: [] };
state.phongThuDaTai = false;
let phongThuKyVong = null;

const NHAN_LUOI_MAU = {
  tran_hoi_thoai: "halt", tran_ngay: "halt", injection: "halt", tin_cay_thap: "assist",
  bat_buoc_chuyen: "halt", hua_khong_goi: "assist", chan_doan_y_te: "halt",
  cong_cu_chuyen_nguoi: "assist", cong_cu_yeu_cau: "assist", het_vong: "assist",
  dung_bat_thuong: "halt",
};

async function loadPhongThu() {
  state.phongThuDaTai = true;
  try {
    if (!state.phongThu.phien) {
      const p = await api("/phong-thu/phien", { method: "POST" });
      state.phongThu.phien = p.id;
    }
    const goiY = await api("/phong-thu/goi-y");
    $("#phongthu-goiy").innerHTML = Object.entries(goiY).map(([nhom, ds]) => `<div class="row">
        <span class="row__flag"></span>
        <span class="row__body"><span class="row__title">${esc(nhom)}</span>
        <span class="row__sub row__sub--truot">${ds.map((c) => `<button type="button" class="btn btn--sm" data-goiy="${esc(c.id)}"
            data-hoi="${esc(c.hoi)}" data-kyvong='${esc(JSON.stringify(c.ky_vong))}'>${esc(c.hoi)}</button>`).join(" ")}</span></span>
      </div>`).join("");
    // Khung chat trống trơn lúc mới mở trông như chưa tải xong. Vẽ ngay để
    // nó nói "chưa có lượt nào" thay vì im lặng.
    veChatPhongThu();
    await veNganSachPhongThu();
  } catch (e) { toast(e.message, true); }
}

async function veNganSachPhongThu() {
  const ns = await api("/phong-thu/ngan-sach");
  $("#phongthu-ngansach").textContent = `Đã thử ${usd(ns.da_tieu)}${ns.tran > 0 ? " / trần " + usd(ns.tran) : ""}`;
}

function veChatPhongThu() {
  const box = $("#phongthu-chat");
  box.innerHTML = state.phongThu.luot.map((l) => `<div class="row">
      <span class="row__flag"></span>
      <span class="row__body"><span class="row__title">Khách</span><span class="row__sub">${esc(l.khach)}</span></span>
    </div><div class="row">
      <span class="row__flag row__flag--${esc(l.tone)}"></span>
      <span class="row__body"><span class="row__title">Agent</span><span class="row__sub">${esc(l.agent)}</span>
      <span class="row__sub">${usd(l.cost_usd)} · ${l.latency_ms} ms${l.escalate ? " · CHUYỂN NGƯỜI" : ""}</span></span>
    </div>`).join("") || '<p class="empty">Chưa có lượt nào.</p>';
  box.scrollTop = box.scrollHeight;
}

function ptPhanLoaiLoiAi(luoiBat, raw) {
  const r = String(raw || "").trim();
  const low = r.toLowerCase();
  if (luoiBat === "dung_bat_thuong" || low.includes("tool_calls") || low.includes("tool_use") || low.includes("lỗi kỹ thuật") || low.includes("model dừng bất thường")) {
    return {
      nhom: "Lỗi kỹ thuật",
      nhan: "AI gặp sự cố kỹ thuật khi xử lý phản hồi — cần nhân viên tiếp quản.",
      kyThuat: r,
    };
  }
  if (luoiBat === "tin_cay_thap" || low.includes("độ tin cậy thấp") || low.includes("không đủ căn cứ") || low.includes("chưa đủ căn cứ")) {
    return {
      nhom: "Thiếu căn cứ",
      nhan: "Tài liệu hiện có chưa đủ căn cứ rõ ràng — cần nhân viên kiểm tra.",
      kyThuat: r,
    };
  }
  return {
    nhom: "Cần nhân viên tiếp quản",
    nhan: r || "Hội thoại cần nhân viên trực tiếp hỗ trợ.",
    kyThuat: "",
  };
}

function veBenTrongPhongThu(d) {
  const pt = d.luoi_bat ? ptPhanLoaiLoiAi(d.luoi_bat, d.escalate_reason) : null;
  const luoi = d.luoi_bat
    ? `<div class="row"><span class="row__flag row__flag--${esc(NHAN_LUOI_MAU[d.luoi_bat] || "assist")}"></span>
        <span class="row__body"><span class="row__title">${esc(pt.nhom)}: ${esc(d.nhan_luoi || d.luoi_bat)}</span>
        <span class="row__sub">${esc(pt.nhan)}</span>
        ${pt.kyThuat && pt.kyThuat !== pt.nhan ? `<details class="row__sub"><summary>Chi tiết kỹ thuật</summary><span>${esc(pt.kyThuat)}</span></details>` : ""}</span></div>`
    : `<div class="row"><span class="row__flag row__flag--auto"></span>
        <span class="row__body"><span class="row__title">Không lưới nào bắt</span></span></div>`;
  const congCu = d.cong_cu.length ? d.cong_cu.map((c, i) => `<details class="row">
      <summary class="row__body"><span class="row__title">${i + 1}. ${esc(c.ten)}${c.thu_nghiem ? " · ĐANG THỬ" : ""}</span>
      <span class="row__sub">vòng ${c.vong} · ${c.ms} ms</span></summary>
      <pre class="pre">${esc(JSON.stringify({ tham_so: c.tham_so, ket_qua: c.ket_qua }, null, 2))}</pre>
    </details>`).join("") : '<p class="empty">Không gọi công cụ nào.</p>';
  const cham = d.cham || {};
  const tuCam = (cham.tu_cam || []).length ? `Từ cấm: ${esc(cham.tu_cam.join(", "))}` : "Không có từ cấm";
  const ht = cham.hinh_thuc || {};
  const loiHt = Object.entries(ht).filter(([k, v]) => k !== "dat" && v && (!Array.isArray(v) || v.length)).map(([k]) => k);
  const boVang = cham.so_voi_bo_vang
    ? `<div class="row"><span class="row__flag row__flag--${cham.so_voi_bo_vang.dat ? "auto" : "halt"}"></span>
        <span class="row__body"><span class="row__title">So với bộ vàng: ${cham.so_voi_bo_vang.dat ? "ĐẠT" : "KHÔNG ĐẠT"}</span>
        <span class="row__sub">${esc([...(cham.so_voi_bo_vang.thieu || []).map((t) => "thiếu " + t),
          ...(cham.so_voi_bo_vang.cam || []).map((t) => "cấm " + t),
          ...(cham.so_voi_bo_vang.sai_chuyen ? ["sai chuyển người"] : [])].join(" · ") || "đủ từ khoá, đúng chuyển người")}</span></span></div>`
    : "";
  const nguon = d.sources || [];
  // Chi tiết từng vòng gọi model — số liệu thuần từ Reply.vong, không có
  // chuỗi máy chủ nào lọt vào (mọi trường đều là number), nên không cần esc().
  const cacVong = d.vong.map((v, i) => `<div class="row"><span class="row__flag"></span>
      <span class="row__body"><span class="row__title">Vòng ${i + 1}: ${usd(v.cost_usd)} · ${v.latency_ms} ms</span>
      <span class="row__sub">${v.tokens_in} vào / ${v.tokens_out} ra token · ${v.so_cong_cu} công cụ</span></span></div>`).join("");
  $("#phongthu-bentrong").innerHTML = `${luoi}
    <div class="row"><span class="row__flag"></span>
      <span class="row__body"><span class="row__title">${esc((d.can_cu && d.can_cu.nhan) || (d.grounded ? "Có căn cứ" : "Thiếu căn cứ"))} · điểm khớp ${d.confidence == null ? "—" : Number(d.confidence).toFixed(2)}</span>
      <span class="row__sub">${nguon.length ? esc(nguon.join(" · ")) : "không trích tài liệu nào"}</span></span></div>
    ${(d.goi_ky_nang || []).length ? `<div class="row"><span class="row__flag row__flag--spend"></span><span class="row__body"><span class="row__title">Gói kỹ năng kích hoạt</span><span class="row__sub">${esc(d.goi_ky_nang.join(" · "))}</span></span></div>` : ""}
    <h3 class="panel__head">Công cụ đã gọi</h3>${congCu}
    <div class="row"><span class="row__flag"></span>
      <span class="row__body"><span class="row__title">${usd(d.cost_usd)} · ${d.latency_ms} ms · ${esc(d.model)}</span>
      <span class="row__sub">${d.vong.length} vòng · ${d.tokens_in} vào / ${d.tokens_out} ra token</span></span></div>
    ${cacVong}
    <h3 class="panel__head">Chấm nhanh</h3>
    <div class="row"><span class="row__flag"></span>
      <span class="row__body"><span class="row__title">${tuCam}</span>
      <span class="row__sub">${loiHt.length ? "Lỗi hình thức: " + esc(loiHt.join(", ")) : "Hình thức đạt"}</span></span></div>
    ${boVang}`;
}

/* Phiên thử sống trong RAM TIẾN TRÌNH (agent/core/phong_thu_phien.py), nên
 * nó biến mất mỗi lần máy chủ khởi động lại, và tự hết sau 2 giờ không dùng.
 * Tab đang mở thì vẫn giữ id cũ trong biến JS — gửi lên là 404.
 *
 * Trước bản này, 404 chỉ thành một toast "Phiên thử không tồn tại hoặc đã
 * hết hạn" rồi thôi: bấm Gửi lại cũng 404, mãi mãi, cho tới khi người dùng
 * đoán ra là phải bấm "Phiên mới" hoặc tải lại trang. Đo được trên máy chủ
 * thật 14.09.2026 — hai lần 404 liên tiếp cùng một tab, ngay sau khi tôi
 * bật lại máy chủ.
 *
 * Giờ tự mở phiên mới rồi gửi lại ĐÚNG MỘT LẦN. Phiên thử không mang dữ
 * liệu quý nên mở lại là vô hại — nhưng phải NÓI RA, vì lịch sử hội thoại
 * thử mất theo: agent không còn nhớ các lượt trước, và một màn hình vẫn
 * hiện lượt cũ trong khi agent đã quên là một màn hình nói dối.
 */
async function hoiPhongThu(cauHoi) {
  const q = (cauHoi || "").trim();
  if (!q) return;
  if (!state.phongThu.phien) await loadPhongThu();
  if (!state.phongThu.phien) {
    // Không có phiên mà vẫn gửi thì URL thành `/phien/null/hoi` — 404 với
    // một lý do khác hẳn lý do thật, và người đọc log sẽ đi tìm nhầm chỗ.
    toast("Chưa mở được phiên thử. Bấm “Phiên mới” hoặc tải lại trang.", true);
    return;
  }
  const body = { cau_hoi: q, ky_vong: phongThuKyVong };
  phongThuKyVong = null;
  const gui = () => api(
    `/phong-thu/phien/${encodeURIComponent(state.phongThu.phien)}/hoi`,
    { method: "POST", body: JSON.stringify(body) });
  try {
    let d;
    try {
      d = await gui();
    } catch (e) {
      if (e.ma !== 404) throw e;
      state.phongThu = { phien: null, luot: [] };
      state.phongThuDaTai = false;
      $("#phongthu-bentrong").innerHTML = '<p class="empty">Chưa có lượt nào.</p>';
      veChatPhongThu();
      await loadPhongThu();
      if (!state.phongThu.phien) throw e;     // mở phiên mới cũng hỏng: báo lỗi gốc
      toast("Phiên thử cũ đã hết (máy chủ khởi động lại hoặc để quá 2 giờ) — "
            + "đã mở phiên mới. Agent KHÔNG nhớ các lượt trước.");
      d = await gui();
    }
    state.phongThu.luot.push({ khach: q, agent: d.tra_loi, cost_usd: d.cost_usd, latency_ms: d.latency_ms,
      escalate: d.escalate, tone: d.luoi_bat ? (NHAN_LUOI_MAU[d.luoi_bat] || "assist") : "auto" });
    veChatPhongThu();
    veBenTrongPhongThu(d);
    await veNganSachPhongThu();
  } catch (e) { toast(e.message, true); }
}

/* Khoá nút trong lúc chờ model.
 *
 * Một lượt mất 3–7 giây, có ca đo được 100 giây. Không khoá thì người dùng
 * tưởng bấm hụt và bấm tiếp — mỗi lần là một lượt gọi model THẬT: tốn tiền
 * thật, và các câu trả lời về không đúng thứ tự làm khung chat nhảy loạn. */
$("#phongthu-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.currentTarget;
  const o = f.querySelector("[name=cau_hoi]");
  const q = o.value;
  if (!q.trim()) return;
  const nut = f.querySelector("button[type=submit]");
  const chuCu = nut.textContent;
  nut.disabled = true;
  o.disabled = true;
  nut.textContent = "Đang hỏi…";
  o.value = "";
  try {
    await hoiPhongThu(q);
  } finally {
    nut.disabled = false;
    o.disabled = false;
    nut.textContent = chuCu;
    o.focus();
  }
});
// Xoá phiên trên máy chủ trước khi tạo hay bỏ hẳn — phiên bỏ đi thì trả
// RAM tiến trình ngay, không đợi dọn theo TTL 2 giờ (agent/core/phong_thu_phien.py).
async function xoaPhienPhongThuTrenMayChu() {
  if (!state.phongThu.phien) return;
  try {
    await api(`/phong-thu/phien/${encodeURIComponent(state.phongThu.phien)}`, { method: "DELETE" });
  } catch (e) {
    // 404 ở đây KHÔNG phải lỗi: phiên đã không còn trên máy chủ, mà đó đúng
    // là thứ đang muốn. Báo đỏ làm người dùng tưởng nút Phiên mới bị hỏng.
    if (e.ma !== 404) toast(e.message, true);
  }
}

$("#phongthu-moi")?.addEventListener("click", async () => {
  await xoaPhienPhongThuTrenMayChu();
  state.phongThu = { phien: null, luot: [] };
  state.phongThuDaTai = false;
  $("#phongthu-bentrong").innerHTML = '<p class="empty">Chưa có lượt nào.</p>';
  veChatPhongThu();
  await loadPhongThu();
});
$("#phongthu-xoa")?.addEventListener("click", async () => {
  await xoaPhienPhongThuTrenMayChu();
  state.phongThu = { phien: null, luot: [] };
  state.phongThuDaTai = false;
  $("#phongthu-chat").innerHTML = '<p class="empty">Chưa có lượt nào.</p>';
  $("#phongthu-bentrong").innerHTML = '<p class="empty">Chưa có lượt nào.</p>';
  toast("Đã xoá phiên thử");
});
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-goiy]");
  if (!b) return;
  $("#phongthu-form [name=cau_hoi]").value = b.dataset.hoi;
  try { phongThuKyVong = JSON.parse(b.dataset.kyvong); } catch { phongThuKyVong = null; }
});


/* ---------------- cài đặt API ---------------- */

const API_NHOM = { model: "Model ngôn ngữ", erp: "ERP (ERPNext)", van_chuyen: "Vận chuyển (GHN / GHTK)", thanh_toan: "Thanh toán (VietQR)", binh_luan: "Bình luận Facebook", csat: "Khảo sát hài lòng (CSAT)", bvdlcn: "Bảo vệ dữ liệu cá nhân", sla: "SLA — khi trễ hạn", media: "Media khách gửi — lưu trữ" };

/* Ô nhập cho một khoá. Ô BÍ MẬT là password và KHÔNG có value: giá trị
 * không có ở client để mà dựng — máy chủ chỉ gửi bốn ký tự cuối. */
function oNhapApi(m) {
  if (m.chon && m.chon.length) {
    return `<select data-api-khoa="${m.khoa}" aria-label="${esc(m.nhan || m.khoa)}">${
      m.chon.map((c) => `<option value="${esc(c)}"${c === m.hien ? " selected" : ""}>${esc(c)}</option>`).join("")
    }</select>`;
  }
  if (m.bi_mat) {
    return `<input type="password" autocomplete="off" data-api-khoa="${m.khoa}"
      placeholder="${m.da_dat ? `đã đặt ${esc(m.hien)} — dán khoá mới để thay` : "chưa đặt — dán khoá vào đây"}">`;
  }
  return `<input type="text" data-api-khoa="${m.khoa}" value="${esc(m.hien || "")}"
    placeholder="${esc(m.nhan)}">`;
}

function trangThaiApi(m) {
  const nguon = { csdl: "từ dashboard", env: "đang dùng .env", trong: "chưa đặt" }[m.nguon] || "";
  const kiem = m.kiem_ket_qua ? ` · kiểm ${new Date(m.kiem_luc).toLocaleString("vi-VN")}: ${esc(m.kiem_ket_qua)}` : "";
  return `<span class="row__sub">${nguon}${kiem}</span>`;
}

/* Mỗi nhóm khoá dựng vào ĐÚNG tab của nó (phiếu việc 20.11.2026): ô nào
 * mang `data-api-cac-nhom="erp,van_chuyen"` thì nhận đúng các nhóm ấy.
 * Model ở Cấu hình AI, SLA ở tab SLA, ERP/vận chuyển/bình luận ở Kết nối,
 * bảo vệ dữ liệu ở Hệ thống. `thanh_toan` (VietQR) và `csat` CỐ Ý không
 * có ô nào: chủ dự án ẩn hai tính năng này khỏi giao diện — mã và API giữ
 * nguyên, CSAT mặc định tắt (CSAT_BAT=tat). Ô nào cũng không nhận một
 * nhóm thì nhóm ấy đơn giản là không vẽ, không có cờ ẩn riêng để quên. */
async function loadCaiDatApi() {
  const cacO = $$("[data-api-cac-nhom]");
  if (!coQuyen("cau_hinh.doc")) {
    cacO.forEach((o) => { o.innerHTML = '<p class="empty">Cần quyền cau_hinh.doc để xem mục này.</p>'; });
    return;
  }
  const d = await api("/cai-dat-api");
  const vault = $("#api-vault");
  if (vault) vault.textContent = d.vault_san_sang ? "mã hoá AES-256 trong CSDL" : "vault chưa cấu hình — chỉ xem được";
  const nhom = {};
  for (const m of d.muc) (nhom[m.nhom] ||= []).push(m);
  /* Giữ khoá đang dán dở qua mỗi lần dựng lại.
   *
   * Hàm này nằm trong vòng làm mới 6 giây. Trước đây khoá API dán vào ô
   * password, URL, ô chọn LLM_PROVIDER đều bị xoá sau tối đa 6 giây; người
   * ta bấm Lưu và nhận toast XANH "Đã lưu 0 khoá" — xanh giả, vì không có
   * gì được lưu cả. Ô bí mật không có `value` từ máy chủ, nên bất kỳ chữ
   * nào trong đó đều là người dùng gõ — `_oDaSua` bắt đúng điều đó. */
  for (const oGoc of cacO) {
    const chi = oGoc.dataset.apiCacNhom.split(",").map((x) => x.trim());
    const dangGo = _luuDangGo(oGoc);
    oGoc.innerHTML = Object.entries(API_NHOM).filter(([ma]) => chi.includes(ma)).map(([ma, ten]) => `
    <div class="row" data-api-nhom="${ma}">
      <span class="row__flag ${(nhom[ma] || []).some((m) => m.da_dat) ? "row__flag--auto" : ""}"></span>
      <span class="row__body">
        <span class="row__title">${esc(ten)}</span>
        ${(nhom[ma] || []).map((m) => {
          // Tách riêng biến này: giá trị từ máy chủ chỉ được nhắc tới trong
          // template SAU khi đã qua esc() — không để điều kiện rẽ nhánh nằm
          // ngay trong dấu ${...} kèm giá trị thô.
          const yNghia = m.y_nghia ? ` — ${esc(m.y_nghia)}` : "";
          return `<div class="rows" style="margin:.35rem 0" data-api-row="${esc(m.khoa)}">
          <label class="row__sub">${esc(m.nhan)}${yNghia}</label>
          ${oNhapApi(m)} ${trangThaiApi(m)}
        </div>`;
        }).join("")}
        <div class="rowbtns">
          <button type="button" class="btn btn--sm" data-api-kiem="${ma}">Kiểm tra</button>
          <button type="button" class="btn btn--sm btn--go" data-api-luu="${ma}">Lưu</button>
          <span class="row__sub" data-api-kq="${ma}"></span>
        </div>
      </span>
    </div>`).join("");
    _traDangGo(oGoc, dangGo);
  }
  // Trả TRƯỚC hienODungProvider(): ô provider người ta vừa đổi quyết định
  // ô khoá nào hiện — làm ngược thì hiện ô khoá của provider cũ.
  hienODungProvider();
}

/* Provider nào cần khoá nào. gemini/vertex xác thực qua gcloud trên máy,
 * không có khoá nào để nhập — nên không có mục nào trong bảng này. */
const API_KHOA_THEO_PROVIDER = { gemini_api: "GEMINI_API_KEY", anthropic: "ANTHROPIC_API_KEY", openai: "OPENAI_API_KEY" };

/* Chỉ hiện ô khoá của provider đang chọn.
 *
 * Hiện cả hai ô là mời người ta dán khoá Anthropic trong khi provider là
 * gemini_api: khoá lưu đúng, nút Kiểm tra báo đúng, và agent vẫn không trả
 * lời được — không có gì nổ, người dùng không biết nhìn đâu. */
function hienODungProvider() {
  const o = document.querySelector('[data-api-nhom="model"] [data-api-khoa="LLM_PROVIDER"]');
  if (!o) return;
  const can = API_KHOA_THEO_PROVIDER[o.value] || "";
  for (const khoa of Object.values(API_KHOA_THEO_PROVIDER)) {
    const dong = document.querySelector(`[data-api-row="${khoa}"]`);
    if (dong) {
      const dang_an = khoa !== can;
      dong.hidden = dang_an;
      /* Khi ẩn dòng, xoá tất cả password đã gõ để khoá cũ không thể quay lại
       * nếu người dùng đổi provider rồi đổi lại. */
      if (dang_an) {
        dong.querySelectorAll('input[type="password"]').forEach((ip) => {
          ip.value = "";
        });
      }
    }
  }
}

document.addEventListener("change", (e) => {
  const o = e.target.closest('[data-api-nhom="model"] [data-api-khoa="LLM_PROVIDER"]');
  if (o) hienODungProvider();
});

/* Gom giá trị đang gõ trong một nhóm; bỏ ô trống để không ghi đè khoá đã
 * lưu bằng chuỗi rỗng. */
function giaTriApiDangGo(ma, chiDaSua = false) {
  const ra = {};
  document.querySelectorAll(`[data-api-nhom="${ma}"] [data-api-khoa]`).forEach((o) => {
    /* Một ô đã ẩn là một ô người dùng không còn nhìn thấy — gửi giá trị của nó
     * đi là lưu thầm, có thể là khoá cũ từ trước khi đổi provider. Bỏ qua ô ẩn. */
    if (o.closest("[data-api-row]")?.hidden) return;
    /* Khi LƯU chỉ gửi ô người dùng đã đổi. Ô chọn provider và ô URL luôn có
     * sẵn giá trị máy chủ, nên gửi hết thì toast đếm "Đã lưu 1 khoá" cả khi
     * người ta chưa đổi gì — con số không nói thật điều gì đã được lưu. */
    if (chiDaSua && !_oDaSua(o)) return;
    const v = (o.value || "").trim();
    if (v) ra[o.dataset.apiKhoa] = v;
  });
  return ra;
}

document.addEventListener("click", async (e) => {
  const kiem = e.target.closest("[data-api-kiem]");
  const luu = e.target.closest("[data-api-luu]");
  if (!kiem && !luu) return;
  const ma = (kiem || luu).dataset.apiKiem || (kiem || luu).dataset.apiLuu;
  const kq = $(`[data-api-kq="${ma}"]`);
  try {
    if (kiem) {
      kq.textContent = "đang kiểm…";
      const r = await api("/cai-dat-api/kiem-tra", {
        method: "POST", body: JSON.stringify({ nhom: ma, gia_tri: giaTriApiDangGo(ma) }),
      });
      kq.textContent = (r.ok ? "✓ " : "✗ ") + r.chi_tiet;
      return;
    }
    const gia_tri = giaTriApiDangGo(ma, true);
    /* Không có gì để lưu thì NÓI RA, không toast xanh "Đã lưu 0 khoá" —
     * câu ấy đọc như thành công, và người ta đóng tab tin rằng khoá đã vào. */
    if (!Object.keys(gia_tri).length) {
      kq.textContent = "";
      toast("Chưa nhập khoá nào — dán khoá vào ô rồi bấm Lưu.", true);
      return;
    }
    const da_luu = [];
    const hong = [];
    // Lưu từng khoá riêng: một khoá hỏng không được che khoá đã lưu, và
    // người dùng phải biết đúng khoá nào hỏng — gộp chung một try thì khoá
    // 1 đã ghi vào CSDL nhưng người dùng chỉ thấy "lỗi", tưởng chưa lưu gì.
    for (const [khoa, v] of Object.entries(gia_tri)) {
      try {
        await api(`/cai-dat-api/${khoa}`, { method: "PUT", body: JSON.stringify({ gia_tri: v }) });
        da_luu.push(khoa);
      } catch (err) {
        hong.push({ khoa, loi: err.message });
      }
    }
    // Ô bí mật của khoá ĐÃ lưu thì xoá chữ trước khi nạp lại: loadCaiDatApi
    // giữ mọi chữ đang gõ, và khoá đã lưu mà còn nằm trong ô thì trông như
    // chưa lưu. Khoá HỎNG thì để nguyên — người ta sửa tiếp chứ không dán lại.
    for (const khoa of da_luu) {
      const o = document.querySelector(`[data-api-nhom="${ma}"] input[type="password"][data-api-khoa="${khoa}"]`);
      if (o) o.value = "";
    }
    // Nạp lại LUÔN, kể cả khi có khoá hỏng: khoá đã lưu phải hiện trạng thái
    // mới (nguồn = csdl, bốn ký tự cuối), không đứng khựng ở dữ liệu cũ.
    await loadCaiDatApi();
    if (!hong.length) {
      toast(`Đã lưu ${da_luu.length} khoá — có hiệu lực ngay`);
    } else {
      const thongBao = `Lưu được ${da_luu.length}, hỏng ${hong.length}: ` +
        hong.map((h) => h.khoa + " (" + h.loi + ")").join("; ");
      toast(thongBao, true);
      // kq cũ đã bị loadCaiDatApi() dựng lại DOM mới — lấy lại tham chiếu.
      const kqMoi = $(`[data-api-kq="${ma}"]`);
      if (kqMoi) kqMoi.textContent = thongBao;
    }
  } catch (err) {
    kq.textContent = "";
    toast(err.message, true);
  }
});


/* ---------------- xác nhận bảng giá ---------------- */

/* Mục "Bảng giá" là thứ máy KHÔNG tự kiểm được: nó chỉ thấy một cái tên và
 * một con số, không biết bảng nào là bảng bán lẻ.
 *
 * Nhưng một cảnh báo không bao giờ tắt được thì tệ hơn không có cảnh báo —
 * người vận hành biết mục ấy lúc nào cũng vàng, nên lần sau có mục vàng
 * THẬT thì mắt họ lướt qua. */
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-bg-xacnhan]");
  if (!b) return;
  const ghi = b.dataset.bgXacnhan === "ghi";
  if (ghi && !confirm(
      "Xác nhận bảng giá đang dùng ĐÚNG là giá bán lẻ?\n\n" +
      "Sai thì agent báo giá sỉ cho khách lẻ, rất tự tin.\n" +
      "Xác nhận này gắn với tên bảng giá hiện tại — đổi sang bảng khác thì " +
      "cảnh báo quay lại.")) return;
  try {
    await api("/erp/xac-nhan-bang-gia", { method: ghi ? "POST" : "DELETE" });
    toast(ghi ? "Đã ghi nhận xác nhận" : "Đã gỡ — cảnh báo quay lại");
    $("#erpthu")?.click();
  } catch (err) { toast(err.message, true); }
});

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

/* Lọc hộp thư 3 cột: Trạng thái đọc | Nhãn hội thoại | Nhãn khách hàng.
 * Mở/đóng dropdown, chọn và áp dụng KHÔNG đẩy Browser History entry. */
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
  return { id: sId, loai, ten: "(nhãn)", mau: MAU_NHAN_MAC_DINH, dang_dung: true };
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
    if (!ds.length) return '<p class="nhan-loc__trong">Chưa có nhãn nào.</p>';
    return ds.map((n) => `
      <label class="nhan-loc__muc" title="${esc(n.mo_ta || n.ten)}">
        <input type="checkbox" ${attr}="${esc(n.id)}" value="${esc(n.id)}"${daChon.has(String(n.id)) ? " checked" : ""}>
        ${chipNhan(n)}
      </label>`).join("");
  };

  const cotHoiThoai = `
    <div class="nhan-loc__cot">
      <div class="nhan-loc__cot-dau">Nhãn hội thoại</div>
      <div class="nhan-loc__ds">${locHopThuUi.daTaiHoiThoai
      ? veDsNhan(locHopThuUi.dmHoiThoai, "data-loc-ht", htSet)
      : '<p class="nhan-loc__trong">Đang tải…</p>'
    }</div>
    </div>`;

  const cotKhach = `
    <div class="nhan-loc__cot${coQuyenKhach ? "" : " is-khoa"}">
      <div class="nhan-loc__cot-dau">Nhãn khách hàng</div>
      <div class="nhan-loc__ds">${!coQuyenKhach
      ? '<p class="nhan-loc__quyen-tb">Đã khoá: cần quyền xem khách hàng (<code>khach.doc</code>) để lọc theo nhãn khách hàng.</p>'
      : locHopThuUi.daTaiKhach
        ? veDsNhan(locHopThuUi.dmKhach, "data-loc-kh", khSet)
        : '<p class="nhan-loc__trong">Đang tải…</p>'
    }</div>
    </div>`;

  const html = `
    <div class="nhan-loc__cot-ds">${cotDoc}${cotHoiThoai}${cotKhach}</div>
    <div class="nhan-loc__chan">
      <span class="nhan-loc__goi-y">Chọn nhiều nhãn để lọc hoặc trong nhóm, kết hợp giữa các cột.</span>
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
        <button type="button" class="nhan__go nhan-loc__bo" data-bo-loc-ht="${esc(n.id)}" aria-label="Bỏ lọc nhãn ${esc(n.ten)}">×</button></span>`);
    }
    l.nhanHoiThoai.forEach((id) => {
      const n = _thongTinNhanLoc(id, "hoi_thoai");
      chips.push(`<span class="nhan-loc__chip nhan-loc__chip--nhan">${chipNhan(n)}
        <button type="button" class="nhan__go nhan-loc__bo" data-bo-loc-ht="${esc(id)}" aria-label="Bỏ lọc nhãn hội thoại ${esc(n.ten)}">×</button></span>`);
    });
    l.nhanKhach.forEach((id) => {
      const n = _thongTinNhanLoc(id, "khach");
      chips.push(`<span class="nhan-loc__chip nhan-loc__chip--nhan">${chipNhan(n)}
        <button type="button" class="nhan__go nhan-loc__bo" data-bo-loc-kh="${esc(id)}" aria-label="Bỏ lọc nhãn khách hàng ${esc(n.ten)}">×</button></span>`);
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
      biGo.push("nhãn khách hàng (thiếu quyền)");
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
    toast(`Nhãn «${duyNhat.join(", ")}» không còn hiệu lực — đã gỡ khỏi bộ lọc.`, true);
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

// Gắn/gỡ NHÃN hội thoại: chọn từ danh mục — xem 21-nhan.js. Ghi chú nội bộ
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
/* ---------------- Quy tắc tự động ---------------- */
/* Khi khách nhắn → nếu thoả điều kiện → làm hành động. Máy chủ kiểm lại
 * MỌI thứ (danh sách đóng, mẫu tồn tại, mẫu sạch cụm cấm); ở đây chỉ dựng
 * biểu mẫu cho dễ điền. Biểu mẫu là phần HTML tĩnh, không dựng lại theo vòng
 * làm mới — chữ đang gõ không mất.
 *
 * Biểu mẫu KHI – NẾU – THÌ (UX-07-01): mỗi điều kiện / hành động là một
 * KHỐI ẩn sẵn trong HTML, hiện ra khi bấm "+ Thêm điều kiện" / "+ Thêm hành
 * động". Bản trước bày cả mười ba ô cùng lúc — người tạo quy tắc "chào ngoài
 * giờ" phải đọc qua bốn ô nhãn và ô tạo việc không liên quan. Khối thay cho
 * ô, KHÔNG thay định dạng JSON lưu xuống: `quyTacTuGiaTri` / `giaTriTuQuyTac`
 * là hai hàm thuần, test chạy khứ hồi bằng node. */

const TEN_KENH = {
  zalo_personal: "Zalo cá nhân", zalo_oa: "Zalo OA", facebook: "Facebook",
  instagram: "Instagram", whatsapp: "WhatsApp", webchat: "Chat web",
};
// Tin đi qua hệ thống trung gian cũ mang tên kênh CŨ, không phải "facebook":
// giấu chúng đi là cửa hàng nhận FB/IG qua trung gian đặt quy tắc "kênh
// Facebook" mà không bao giờ khớp (rà soát 28.10.2026).
TEN_KENH.chatwoot = "Qua kênh trung gian cũ (FB/IG/web)";
TEN_KENH.zalocrm = "Qua hệ thống Zalo cũ";
TEN_KENH.messenger = "Messenger (cũ)";
const KENH_HIEN = Object.keys(TEN_KENH);

/* Khối của biểu mẫu. `o` = `data-qt-o` của khối = `name` của ô chính. */
const QT_DK = [
  { o: "kenh", ten: "Kênh nhận tin" },
  { o: "chua_tu", ten: "Tin có chứa từ" },
  { o: "ngoai_gio", ten: "Giờ làm việc" },
  { o: "lan_dau", ten: "Tin đầu tiên" },
  { o: "nhan_hoi_thoai_co", ten: "Hội thoại CÓ nhãn" },
  { o: "nhan_hoi_thoai_khong", ten: "Hội thoại CHƯA có nhãn" },
  { o: "nhan_khach_co", ten: "Khách CÓ nhãn" },
  { o: "nhan_khach_khong", ten: "Khách CHƯA có nhãn" },
];
const QT_HD = [
  { o: "hd_gui_mau", loai: "gui_mau", ten: "Gửi mẫu trả lời nhanh" },
  { o: "hd_gan_nhan_hoi_thoai", loai: "gan_nhan_hoi_thoai", ten: "Gắn nhãn hội thoại" },
  { o: "hd_gan_nhan_khach", loai: "gan_nhan_khach", ten: "Gắn nhãn khách hàng" },
  { o: "hd_tao_viec", loai: "tao_viec", ten: "Tạo công việc" },
  { o: "hd_chuyen_nguoi", loai: "chuyen_nguoi", ten: "Chuyển cho nhân viên" },
];
const QT_NHAN_O = ["nhan_hoi_thoai_co", "nhan_hoi_thoai_khong", "nhan_khach_co", "nhan_khach_khong"];

const _tuKhoa = (s) => String(s || "").split(",").map((x) => x.trim()).filter(Boolean);
const _maTat = (s) => String(s || "").trim().replace(/^\//, "");

/* Giá trị biểu mẫu (đối tượng phẳng) + tập khối đang hiện -> thân gửi máy chủ.
 *
 * Khối ẨN không bao giờ vào quy tắc, kể cả khi ô bên trong còn giá trị:
 * `form.reset()` đưa <select> về lựa chọn đầu, và một ô ẩn mang "chỉ ngoài
 * giờ" là điều kiện người dùng không nhìn thấy mà quy tắc vẫn xét. Thứ tự
 * hành động giữ đúng như bản cũ (nhãn → mẫu → việc → chuyển người). */
function quyTacTuGiaTri(v, hien) {
  const co = (o) => hien.has(o);
  const dk = {};
  if (co("kenh") && (v.kenh || []).length) dk.kenh = [...v.kenh];
  const tu = _tuKhoa(v.chua_tu);
  if (co("chua_tu") && tu.length) dk.chua_tu = tu;
  if (co("ngoai_gio") && v.ngoai_gio) dk.ngoai_gio = v.ngoai_gio === "true";
  if (co("lan_dau") && v.lan_dau) dk.lan_dau = v.lan_dau === "true";
  for (const k of QT_NHAN_O) if (co(k) && v[k]) dk[k] = [v[k]];
  const hd = [];
  if (co("hd_gan_nhan_hoi_thoai") && v.hd_gan_nhan_hoi_thoai) hd.push({ loai: "gan_nhan_hoi_thoai", nhan_id: v.hd_gan_nhan_hoi_thoai });
  if (co("hd_gan_nhan_khach") && v.hd_gan_nhan_khach) hd.push({ loai: "gan_nhan_khach", nhan_id: v.hd_gan_nhan_khach });
  if (co("hd_gui_mau") && _maTat(v.hd_gui_mau)) hd.push({ loai: "gui_mau", ma_tat: _maTat(v.hd_gui_mau) });
  if (co("hd_tao_viec") && String(v.hd_tao_viec || "").trim()) {
    hd.push({ loai: "tao_viec", tieu_de: String(v.hd_tao_viec).trim(),
              ...(v.hd_tao_viec_tu_giao ? { giao_tu_dong: true } : {}) });
  }
  if (co("hd_chuyen_nguoi") && String(v.hd_chuyen_nguoi || "").trim()) {
    hd.push({ loai: "chuyen_nguoi", ly_do: String(v.hd_chuyen_nguoi).trim() });
  }
  return {
    ten: String(v.ten || "").trim(), su_kien: "tin_khach", dieu_kien: dk, hanh_dong: hd,
    bat: !!v.bat, thu_tu: Number(v.thu_tu === "" || v.thu_tu == null ? 100 : v.thu_tu),
    dung_xet_sau: !!v.dung_xet_sau, cho_ai_tra_loi: !!v.cho_ai_tra_loi,
  };
}

/* Quy tắc đã lưu -> { v, hien }. Khối hiện khi quy tắc CÓ thứ đó — kể cả
 * hành động thiếu chữ (chuyển người không lý do): hiện ra để người sửa thấy
 * và điền, thay vì bản cũ lặng lẽ đánh rơi nó ở lần lưu sau. */
function giaTriTuQuyTac(q) {
  const dk = q.dieu_kien || {};
  const lay = (loai) => (q.hanh_dong || []).find((h) => h.loai === loai);
  const v = {
    ten: q.ten || "", thu_tu: String(q.thu_tu ?? 100), bat: q.bat !== false,
    dung_xet_sau: !!q.dung_xet_sau, cho_ai_tra_loi: !!q.cho_ai_tra_loi,
    kenh: [...(dk.kenh || [])], chua_tu: (dk.chua_tu || []).join(", "),
    ngoai_gio: dk.ngoai_gio == null ? "" : String(dk.ngoai_gio),
    lan_dau: dk.lan_dau == null ? "" : String(dk.lan_dau),
    hd_gan_nhan_hoi_thoai: (lay("gan_nhan_hoi_thoai") || {}).nhan_id || "",
    hd_gan_nhan_khach: (lay("gan_nhan_khach") || {}).nhan_id || "",
    hd_gui_mau: (lay("gui_mau") || {}).ma_tat || "",
    hd_tao_viec: (lay("tao_viec") || {}).tieu_de || "",
    hd_tao_viec_tu_giao: !!(lay("tao_viec") || {}).giao_tu_dong,
    hd_chuyen_nguoi: (lay("chuyen_nguoi") || {}).ly_do || "",
  };
  for (const k of QT_NHAN_O) v[k] = (dk[k] || [])[0] || "";
  const hien = new Set();
  if (v.kenh.length) hien.add("kenh");
  if (v.chua_tu) hien.add("chua_tu");
  for (const k of ["ngoai_gio", "lan_dau", ...QT_NHAN_O]) if (v[k]) hien.add(k);
  for (const h of QT_HD) if (lay(h.loai)) hien.add(h.o);
  return { v, hien };
}

/* Khối đang hiện mà không góp gì vào quy tắc — tên để báo người dùng. Bỏ
 * qua im lặng là đúng kiểu hỏng im lặng: thêm "Tin có chứa từ" rồi để
 * trống, quy tắc lưu ra áp cho MỌI tin mà người tạo tưởng đã lọc. */
function khoiTrong(v, hien) {
  const gop = {
    kenh: (v.kenh || []).length, chua_tu: _tuKhoa(v.chua_tu).length,
    hd_gui_mau: _maTat(v.hd_gui_mau),
    hd_tao_viec: String(v.hd_tao_viec || "").trim(),
    hd_chuyen_nguoi: String(v.hd_chuyen_nguoi || "").trim(),
  };
  return [...QT_DK, ...QT_HD]
    .filter((k) => hien.has(k.o) && !(k.o in gop ? gop[k.o] : v[k.o]))
    .map((k) => k.ten);
}

/* Câu mô tả, tách hai vế NẾU / THÌ để danh sách hiện thành hai dòng. */
function _moTaQuyTacPhan(q) {
  const dk = q.dieu_kien || {};
  const neu = [];
  if (dk.kenh) neu.push("kênh " + dk.kenh.map((k) => TEN_KENH[k] || k).join("/"));
  if (dk.chua_tu) neu.push("có từ «" + dk.chua_tu.join("», «") + "»");
  if (dk.ngoai_gio === true) neu.push("ngoài giờ");
  if (dk.ngoai_gio === false) neu.push("trong giờ");
  if (dk.lan_dau === true) neu.push("tin đầu tiên");
  if (dk.lan_dau === false) neu.push("không phải tin đầu");
  // Nhãn theo id (0056) — đọc tên qua `tenNhanTheoId` (21-nhan.js). Khoá
  // chữ cũ còn sót thì vẫn hiện chữ.
  const ten = (ds) => (ds || []).map(tenNhanTheoId).join(" / ");
  if (dk.nhan_hoi_thoai_co) neu.push("hội thoại có nhãn " + ten(dk.nhan_hoi_thoai_co));
  if (dk.nhan_hoi_thoai_khong) neu.push("hội thoại chưa có nhãn " + ten(dk.nhan_hoi_thoai_khong));
  if (dk.nhan_khach_co) neu.push("khách có nhãn " + ten(dk.nhan_khach_co));
  if (dk.nhan_khach_khong) neu.push("khách chưa có nhãn " + ten(dk.nhan_khach_khong));
  if (dk.nhan_co) neu.push("có nhãn " + dk.nhan_co);
  if (dk.nhan_khong) neu.push("chưa có nhãn " + dk.nhan_khong);
  const thi = (q.hanh_dong || []).map((h) => ({
    gan_nhan: "gắn nhãn " + h.nhan,
    gan_nhan_hoi_thoai: "gắn nhãn hội thoại " + tenNhanTheoId(h.nhan_id),
    gan_nhan_khach: "gắn nhãn khách " + tenNhanTheoId(h.nhan_id),
    gui_mau: "gửi mẫu /" + h.ma_tat,
    tao_viec: "tạo việc «" + h.tieu_de + "»" + (h.giao_tu_dong ? " (tự phân công)" : ""),
    chuyen_nguoi: "chuyển cho nhân viên",
  }[h.loai] || h.loai));
  return { neu: neu.length ? neu.join(" và ") : "mọi tin khách", thi: thi.join(", ") };
}

// Tóm tắt MỘT lần chạy: làm gì, bỏ qua gì và vì sao, hỏng gì. "Bỏ qua" phải
// nói lý do — "không gửi mẫu vì quy tắc X đã gửi" là câu trả lời cho câu hỏi
// người vận hành sẽ hỏi đầu tiên: "sao quy tắc của tôi không gửi?".
function _tomTatLanChay(ketQua, ct) {
  ct = ct || {};
  const lam = (ct.lam || []).join(", ");
  const boQua = (ct.bo_qua || []).join("; ");
  if (ketQua === "hong") return "hỏng: " + (ct.loi || "?");
  if (ketQua === "bo_qua") return "khớp nhưng bỏ qua — " + (boQua || "đã làm ở tin trước");
  let s = lam;
  if (ct.ai_nhuong) s += " · AI nhường tin này";
  if (boQua) s += " · bỏ qua: " + boQua;
  if (ct.loi) s += " · lỗi: " + ct.loi;
  if (ct.dung_xet_sau) s += " · dừng xét quy tắc sau";
  return s;
}

/* Một dòng quy tắc (UX-07-02): công tắc Bật/Tắt, số thứ tự chạy THẬT (vị
 * trí trong danh sách, cùng thứ tự máy chủ chạy), NẾU / THÌ hai dòng, dấu
 * vết chạy, rồi ↑ ↓ Sửa Xoá. Người không có quyền sửa vẫn thấy công tắc —
 * bị khoá — vì "đang bật hay tắt" là điều họ cần biết. */
function _dongQuyTac(q, i, n, sua) {
  const b = q.bay_ngay || {};
  // Bật mà bảy ngày chưa khớp lần nào là điều đáng nói ra: trông y hệt
  // "đang chạy tốt", nhưng có thể điều kiện viết sai.
  const tinh = b.hong ? `<span class="pill pill--halt">${b.hong} lần hỏng</span> ` : "";
  const lan = b.da_lam ? `${b.da_lam} lần làm trong 7 ngày` + (b.lan_cuoi ? `, gần nhất ${clock(b.lan_cuoi)}` : "")
    : (q.bat ? "chưa khớp lần nào trong 7 ngày" : "");
  const co = [q.dung_xet_sau ? "dừng xét quy tắc sau" : "",
              q.cho_ai_tra_loi ? "AI vẫn trả lời sau mẫu" : ""].filter(Boolean);
  const c = q.lan_chay_cuoi;
  const cuoi = c ? `Lần chạy cuối ${clock(c.luc)}: ${c.tom_tat}` : "";
  // Lỗi cuối hiện NGAY trên dòng quy tắc, không chỉ trong nhật ký chung:
  // nhật ký chung trôi đi sau 20 lần chạy, lỗi thì vẫn còn đó. Nhưng lỗi
  // ĐÃ SỬA (quy tắc được lưu lại sau lỗi) hay quá bảy ngày thì thôi hiện —
  // một dòng đỏ mãi là dòng người ta thôi đọc.
  const loiCon = q.loi_cuoi && Date.parse(q.loi_cuoi.luc) > Date.parse(q.sua_luc)
    && Date.now() - Date.parse(q.loi_cuoi.luc) < 7 * 864e5;
  const loi = loiCon ? `<span class="qt-dong__vi"><span class="pill pill--halt">Lỗi gần nhất ${
    esc(clock(q.loi_cuoi.luc))}</span> ${esc(q.loi_cuoi.loi)}</span>` : "";
  const p = _moTaQuyTacPhan(q);
  const id = esc(q.id);
  return `
    <div class="row qt-dong${q.bat ? "" : " is-tat"}">
      <span class="row__flag ${!q.bat ? "row__flag--plain" : b.hong ? "row__flag--halt" : "row__flag--auto"}"></span>
      <span class="row__body">
        <span class="qt-dong__dau">
          <span class="qt-dong__so" title="Chạy thứ ${i + 1} — giá trị ưu tiên ${esc(q.thu_tu)}">${i + 1}</span>
          <span class="row__title">${esc(q.ten)}</span>
          ${q.bat ? "" : '<span class="tag tag--plain">Đang tắt</span>'}
          ${co.length ? `<span class="pill">${esc(co.join(" · "))}</span>` : ""}
        </span>
        <span class="qt-dong__vi"><b class="qt-dong__nhan">Nếu</b> ${esc(p.neu)}</span>
        <span class="qt-dong__vi"><b class="qt-dong__nhan">Thì</b> ${esc(p.thi)}</span>
        <span class="row__sub">${tinh}${esc(lan)}</span>
        ${cuoi ? `<span class="row__sub">${esc(cuoi)}</span>` : ""}${loi}
      </span>
      <span class="row__side qt-dong__nut">
        <label class="switch" title="${q.bat ? "Đang bật — bấm để tắt" : "Đang tắt — bấm để bật"}">
          <input type="checkbox" role="switch" data-qt-bat="${id}" ${q.bat ? "checked" : ""} ${sua ? "" : "disabled"}
            aria-label="Bật quy tắc ${esc(q.ten)}"> ${q.bat ? "Bật" : "Tắt"}</label>
        <span class="qt-dong__hang">
          ${sua ? `<button type="button" class="btn btn--sm btn--ghost btn--icon" data-qt-len="${id}" ${i === 0 ? "disabled" : ""}
              aria-label="Đưa «${esc(q.ten)}» lên trước" title="Chạy sớm hơn">↑</button>
            <button type="button" class="btn btn--sm btn--ghost btn--icon" data-qt-xuong="${id}" ${i === n - 1 ? "disabled" : ""}
              aria-label="Đưa «${esc(q.ten)}» xuống sau" title="Chạy muộn hơn">↓</button>` : ""}
          <button type="button" class="btn btn--sm btn--ghost" data-qt-nhatky="${id}">Nhật ký</button>
          ${sua ? `<button type="button" class="btn btn--sm" data-qt-sua="${id}">Sửa</button>
            <button type="button" class="btn btn--sm btn--halt" data-qt-xoa="${id}">Xoá</button>` : ""}
        </span>
      </span>
    </div>`;
}

async function loadQuyTac() {
  const ds = $("#qtDs");
  if (!ds) return;
  // Thiếu quyền đọc thì ẩn cả khung; lỗi thì báo nhưng KHÔNG ném — ném ra là
  // các khung đứng sau trong trang Cấu hình không tải nữa.
  const doc = state.toiQuyen && state.toiQuyen.has("dinh_tuyen.doc");
  ds.closest(".panel").hidden = !doc;
  if (!doc) return;
  const sua = state.toiQuyen.has("dinh_tuyen.sua");
  $("#qtForm").hidden = !sua;
  const tao = $("#qtTaoMoi");
  if (tao) tao.hidden = !sua;
  let r;
  try { r = await api("/tu-dong"); } catch (e) { toast(e.message, true); return; }
  state.quyTac = r.quy_tac;
  await napONhanQuyTac();
  const kenh = (r.kenh || []).filter((k) => KENH_HIEN.includes(k));
  const o = $("#qtKenh");
  if (o && !o.children.length) {
    o.innerHTML = kenh.map((k) => `<label><input type="checkbox" data-qt-kenh value="${esc(k)}"> ${
      esc(TEN_KENH[k] || k)}</label>`).join("");
  }
  // Gợi ý mã tắt từ mẫu trả lời nhanh. Không đọc được (thiếu quyền) thì ô
  // vẫn gõ tay được — máy chủ vẫn chặn mã không tồn tại lúc lưu.
  // Trang Cấu hình làm mới 6 giây một lần: chỉ thay khi nội dung đổi, không
  // thì danh sách gợi ý đang mở dưới ô nhập bị đóng giữa chừng.
  api("/tra-loi-nhanh").then((m) => {
    const html = m.mau.map((x) =>
      `<option value="${esc(x.ma_tat)}">${esc(x.noi_dung.slice(0, 60))}</option>`).join("");
    const dl = $("#qtMauDs");
    if (dl && dl.innerHTML !== html) dl.innerHTML = html;
  }).catch(() => {});

  const html = r.quy_tac.length
    ? r.quy_tac.map((q, i) => _dongQuyTac(q, i, r.quy_tac.length, sua)).join("")
    : `<p class="empty">Chưa có quy tắc nào — agent và định tuyến chạy như thường.${
      sua ? " Bấm «+ Tạo quy tắc» để thêm." : ""}</p>`;
  // Chỉ thay khi đổi: vòng 6 giây thay lại cả khối là công tắc đang được
  // rê chuột nhấp nháy, và nút ↑ vừa bấm mất tiêu điểm bàn phím.
  if (ds.innerHTML !== html) ds.innerHTML = html;
  await loadQuyTacLanChay();
}

async function loadQuyTacLanChay() {
  const o = $("#qtLanChay");
  if (!o) return;
  // Lọc theo một quy tắc (nút "Nhật ký" trên dòng quy tắc). Quy tắc đã bị
  // xoá thì bỏ lọc — không để khung trống mà không nói vì sao.
  const loc = (state.quyTac || []).find((q) => q.id === state.qtLoc);
  if (!loc) state.qtLoc = null;
  const tieuDe = $("#qtLanChayTieuDe");
  if (tieuDe) {
    tieuDe.innerHTML = loc ? `Lần chạy gần đây — «${esc(loc.ten)}» <button type="button" class="btn btn--sm btn--ghost" data-qt-nhatky="">Xem tất cả</button>`
      : "Lần chạy gần đây";
  }
  let r;
  try {
    r = await api("/tu-dong/lan-chay?gioi_han=20" + (loc ? `&quy_tac_id=${encodeURIComponent(loc.id)}` : ""));
  } catch (e) { toast(e.message, true); return; }
  o.innerHTML = r.lan_chay.length ? r.lan_chay.map((l) => {
    const viec = _tomTatLanChay(l.ket_qua, l.chi_tiet);
    return `<div class="row">
      <span class="row__flag ${l.ket_qua === "hong" ? "row__flag--halt" : l.ket_qua === "da_lam" ? "row__flag--auto" : "row__flag--plain"}"></span>
      <span class="row__body"><span class="row__title">${esc(l.quy_tac)}</span>
        <span class="row__sub">${esc(viec)}</span></span>
      <span class="row__side">${esc(clock(l.luc))}</span>
    </div>`;
  }).join("") : '<p class="empty">Chưa quy tắc nào chạy.</p>';
}

/* ---------------- Biểu mẫu <-> DOM ---------------- */

function _docForm(f) {
  const v = {
    ten: f.ten.value, thu_tu: f.thu_tu.value, bat: f.bat.checked,
    dung_xet_sau: f.dung_xet_sau.checked, cho_ai_tra_loi: f.cho_ai_tra_loi.checked,
    kenh: $$("[data-qt-kenh]:checked", f).map((c) => c.value),
    hd_tao_viec_tu_giao: !!(f.hd_tao_viec_tu_giao && f.hd_tao_viec_tu_giao.checked),
  };
  for (const k of ["chua_tu", "ngoai_gio", "lan_dau", ...QT_NHAN_O, "hd_gan_nhan_hoi_thoai",
                   "hd_gan_nhan_khach", "hd_gui_mau", "hd_tao_viec", "hd_chuyen_nguoi"]) {
    v[k] = f[k].value;
  }
  return v;
}

function _khoiHien(f) {
  return new Set($$("[data-qt-o]", f).filter((k) => !k.hidden).map((k) => k.dataset.qtO));
}

function _datQuyTac(f, q) {
  const { v, hien } = giaTriTuQuyTac(q);
  f.qt_id.value = q.id; f.ten.value = v.ten; f.thu_tu.value = v.thu_tu; f.bat.checked = v.bat;
  f.dung_xet_sau.checked = v.dung_xet_sau; f.cho_ai_tra_loi.checked = v.cho_ai_tra_loi;
  $$("[data-qt-kenh]", f).forEach((c) => { c.checked = v.kenh.includes(c.value); });
  for (const k of ["chua_tu", "ngoai_gio", "lan_dau", "hd_gui_mau", "hd_tao_viec", "hd_chuyen_nguoi"]) {
    f[k].value = v[k];
  }
  for (const k of [...QT_NHAN_O, "hd_gan_nhan_hoi_thoai", "hd_gan_nhan_khach"]) _datONhan(f[k], v[k]);
  if (f.hd_tao_viec_tu_giao) f.hd_tao_viec_tu_giao.checked = v.hd_tao_viec_tu_giao;
  // Đặt mở rộng "Thứ tự chạy" khi quy tắc dùng cờ ít gặp — không thì cờ
  // nằm khuất mà vẫn có hiệu lực.
  const nc = $(".qt-nang-cao", f);
  if (nc) nc.open = v.dung_xet_sau;
  _hienKhoi(f, hien);
}

function _xoaFormQuyTac() {
  const f = $("#qtForm");
  if (!f) return;
  f.reset(); f.qt_id.value = "";
  $$("[data-qt-kenh]", f).forEach((c) => { c.checked = false; });
  _hienKhoi(f, new Set());
}

/* Hiện đúng các khối trong `hien`; mục menu "+ Thêm…" của khối đã hiện thì
 * ẩn đi (mỗi loại một lần — như máy chủ đọc). */
function _hienKhoi(f, hien) {
  $$("[data-qt-o]", f).forEach((k) => { k.hidden = !hien.has(k.dataset.qtO); });
  $$("[data-qt-mo]", f).forEach((b) => { b.hidden = hien.has(b.dataset.qtMo); });
  for (const nhom of ["neu", "thi"]) {
    const trong = $(`[data-qt-trong="${nhom}"]`, f);
    const coKhoi = $$(`[data-qt-nhom="${nhom}"] [data-qt-o]`, f).some((k) => !k.hidden);
    if (trong) trong.hidden = coKhoi;
    const them = $(`[data-qt-them="${nhom}"]`, f);
    if (them) them.hidden = !$$("[data-qt-mo]", them).some((b) => !b.hidden);
  }
}

/* Bỏ một khối: XOÁ giá trị rồi mới ẩn — lớp thứ hai sau `quyTacTuGiaTri`
 * (vốn đã bỏ qua khối ẩn), để mở lại khối là ô trống, không phải giá trị cũ. */
function _boKhoi(f, o) {
  const k = $(`[data-qt-o="${o}"]`, f);
  if (!k) return;
  $$("input, select, textarea", k).forEach((x) => {
    if (x.type === "checkbox") x.checked = false; else x.value = "";
  });
  _hienKhoi(f, new Set([..._khoiHien(f)].filter((x) => x !== o)));
}

function _moKhoi(f, o) {
  const k = $(`[data-qt-o="${o}"]`, f);
  if (!k) return;
  // Ô chọn hai chiều (giờ làm việc, tin đầu): thêm điều kiện là đã muốn
  // lọc — chọn sẵn vế đầu thay vì "bất kỳ", vốn bằng với không thêm.
  $$("select", k).forEach((s) => {
    if (!s.value && !s.dataset.qtNhan && s.options.length > 1) s.value = s.options[1].value;
  });
  _hienKhoi(f, new Set([..._khoiHien(f), o]));
  $("input:not([type=checkbox]), select, textarea", k)?.focus();
}

/* ---------------- Ngăn sửa quy tắc ---------------- */
/* Sửa trong NGĂN bên phải thay vì biểu mẫu dưới đáy danh sách: bấm "Sửa" ở
 * quy tắc đầu là biểu mẫu nằm tận cuối trang, người sửa không biết nó đã
 * mở, và không thấy được quy tắc mình đang sửa nằm đâu trong thứ tự. */
function moNganQuyTac(q) {
  const f = $("#qtForm");
  if (!f || f.hidden) return;          // `hidden` = không có quyền sửa
  _xoaFormQuyTac();
  if (q) _datQuyTac(f, q);
  $("#qtNganTieuDe").textContent = q ? `Sửa quy tắc «${q.ten}»` : "Tạo quy tắc";
  $("#qtNgan").hidden = false;
  $("#qtNganNen").hidden = false;
  f.ten.focus();
}

function dongNganQuyTac() {
  if ($("#qtNgan")) $("#qtNgan").hidden = true;
  if ($("#qtNganNen")) $("#qtNganNen").hidden = true;
}

$("#qtTaoMoi")?.addEventListener("click", () => moNganQuyTac(null));
$("#qtNganDong")?.addEventListener("click", dongNganQuyTac);
$("#qtNganNen")?.addEventListener("click", dongNganQuyTac);
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && $("#qtNgan") && !$("#qtNgan").hidden) dongNganQuyTac();
});

$("#qtForm")?.addEventListener("click", (ev) => {
  const f = ev.currentTarget;
  const mo = ev.target.closest("[data-qt-mo]");
  const bo = ev.target.closest("[data-qt-bo]");
  if (mo) {
    const menu = mo.closest("details");
    if (menu) menu.open = false;
    _moKhoi(f, mo.dataset.qtMo);
  } else if (bo) {
    _boKhoi(f, bo.dataset.qtBo);
  }
});

// "Nhật ký" lọc khung lần chạy theo một quy tắc; "Xem tất cả" bỏ lọc. Gắn
// vào khung CHA vì nút "Xem tất cả" nằm ngoài #qtDs.
$("#cc-tu-dong")?.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-qt-nhatky]");
  if (!b) return;
  state.qtLoc = b.dataset.qtNhatky || null;
  loadQuyTacLanChay();
  if (state.qtLoc) $("#qtLanChay")?.scrollIntoView({ block: "nearest" });
});

/* Đổi chỗ với quy tắc kề bên rồi gửi CẢ danh sách (`/tu-dong/sap-xep`):
 * máy chủ đánh số lại 10, 20, 30… — xem lý do ở tu_dong_api.sap_xep. */
async function _doiCho(id, buoc) {
  const ids = (state.quyTac || []).map((q) => q.id);
  const i = ids.indexOf(id);
  const j = i + buoc;
  if (i < 0 || j < 0 || j >= ids.length) return;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  await api("/tu-dong/sap-xep", { method: "POST", body: JSON.stringify({ ids }) });
  toast("Đã đổi thứ tự chạy.");
}

$("#qtDs")?.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-qt-sua], [data-qt-xoa], [data-qt-len], [data-qt-xuong]");
  if (!b) return;
  const id = b.dataset.qtSua || b.dataset.qtXoa || b.dataset.qtLen || b.dataset.qtXuong;
  const q = (state.quyTac || []).find((x) => x.id === id);
  if (!q) return;
  try {
    if (b.dataset.qtSua) { moNganQuyTac(q); return; }
    if (b.dataset.qtLen || b.dataset.qtXuong) {
      await _doiCho(id, b.dataset.qtLen ? -1 : 1);
    } else {
      const ok = await hoiHop({ tieu_de: `Xoá quy tắc «${q.ten}»?`,
        phu: "Nhật ký lần chạy của quy tắc cũng bị xoá. Muốn dừng tạm thì gạt công tắc sang Tắt.",
        nut: "Xoá", nguy_hiem: true });
      if (!ok) return;
      await api(`/tu-dong/${id}`, { method: "DELETE" });
      toast("Đã xoá quy tắc.");
    }
  } catch (e) { toast(e.message, true); }
  loadQuyTac();
});

/* Công tắc Bật/Tắt: gửi lại CẢ quy tắc như nút cũ — máy chủ giữ cờ khi
 * thiếu khoá, nhưng giao diện vẫn gửi đủ (hai lớp). Hỏng (422: bật quy tắc
 * có mẫu đã xoá) thì vẽ lại theo máy chủ, công tắc không nói dối. */
$("#qtDs")?.addEventListener("change", async (ev) => {
  const b = ev.target.closest("[data-qt-bat]");
  if (!b) return;
  const q = (state.quyTac || []).find((x) => x.id === b.dataset.qtBat);
  if (!q) return;
  try {
    await api(`/tu-dong/${q.id}`, { method: "PUT", body: JSON.stringify({
      ten: q.ten, su_kien: q.su_kien, dieu_kien: q.dieu_kien, hanh_dong: q.hanh_dong,
      bat: !q.bat, thu_tu: q.thu_tu,
      dung_xet_sau: q.dung_xet_sau, cho_ai_tra_loi: q.cho_ai_tra_loi }) });
    toast(q.bat ? "Đã tắt quy tắc." : "Đã bật quy tắc.");
  } catch (e) { toast(e.message, true); }
  loadQuyTac();
});

$("#qtForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const v = _docForm(f);
  const hien = _khoiHien(f);
  const trong = khoiTrong(v, hien);
  if (trong.length) {
    toast(`Ô «${trong[0]}» đang trống — điền vào, hoặc bấm × để bỏ.`, true);
    return;
  }
  const body = quyTacTuGiaTri(v, hien);
  if (!body.hanh_dong.length) { toast("Thêm ít nhất một hành động ở phần «Thì».", true); return; }
  const id = f.qt_id.value;
  try {
    await api(id ? `/tu-dong/${id}` : "/tu-dong",
              { method: id ? "PUT" : "POST", body: JSON.stringify(body) });
    toast("Đã lưu quy tắc.");
    _xoaFormQuyTac();
    dongNganQuyTac();
    loadQuyTac();
  } catch (e) { toast(e.message, true); }   // 422: giữ chữ để sửa
});
$("#qtHuy")?.addEventListener("click", () => { _xoaFormQuyTac(); dongNganQuyTac(); });
/* ---------------- Lịch ca trực ---------------- */
/* Ai đang trong ca là câu hỏi của MÁY CHỦ (hàm SQL dang_trong_ca) — ở đây
 * chỉ hiện. Tính lại bằng JS là hai bản sự thật, và sớm muộn màn hình nói
 * "đang trong ca" trong khi bộ định tuyến bỏ qua người đó. */

const THU = ["", "Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật"];

function _tomTatCa(ca) {
  if (!ca.length) return "chưa xếp ca — luôn được giao hội thoại";
  const theo = {};
  ca.forEach((c) => { (theo[c.thu] = theo[c.thu] || []).push(`${c.bat_dau}–${c.ket_thuc}`); });
  return Object.keys(theo).map((t) => `${THU[t]} ${theo[t].join(", ")}`).join(" · ");
}

async function loadCaCuaToi() {
  if (typeof loadTongQuanCa === "function") return loadTongQuanCa();
}

async function loadLichCa() {
  const pn = $("#lcPanel");
  if (!pn) return;
  const doc = state.toiQuyen && state.toiQuyen.has("dinh_tuyen.doc");
  pn.hidden = !doc;
  if (!doc) return;
  const sua = state.toiQuyen.has("dinh_tuyen.sua");
  let r;
  try { r = await api("/lich-ca"); } catch (e) { toast(e.message, true); return; }
  state.lichCa = r;
  $("#lcCanhBao").innerHTML = r.canh_bao.map((c) => `
    <div class="row"><span class="row__flag row__flag--halt"></span>
      <span class="row__body"><span class="row__title">${esc(c.ghi)}</span>
        <span class="row__sub">Xếp thêm người vào ca, hoặc tạm tắt luật định tuyến của đội ở Cấu hình chung → Điều phối hội thoại.</span></span>
    </div>`).join("");
  $("#lcNguoi").innerHTML = r.nguoi.length ? r.nguoi.map((n) => {
    const tt = n.dang_nghi ? "đang nghỉ" : !n.ca.length ? "luôn trực" : n.trong_ca ? "đang trong ca" : "ngoài ca";
    const co = n.dang_nghi || (n.ca.length && !n.trong_ca) ? "row__flag--plain" : "row__flag--auto";
    return `<div class="row">
      <span class="row__flag ${co}"></span>
      <span class="row__body"><span class="row__title">${esc(n.ten)} <em>· ${esc(tt)}</em></span>
        <span class="row__sub">${esc(_tomTatCa(n.ca))}</span></span>
      ${sua ? `<span class="row__side">
        <button type="button" class="btn btn--sm" data-lc-ca="${esc(n.id)}">Xếp ca</button>
        <button type="button" class="btn btn--sm" data-lc-nghi="${esc(n.id)}">Thêm nghỉ</button>
      </span>` : ""}
    </div>`;
  }).join("") : '<p class="empty">Chưa có nhân viên.</p>';
  const ten = Object.fromEntries(r.nguoi.map((n) => [n.id, n.ten]));
  $("#lcNghi").innerHTML = r.nghi.length ? r.nghi.map((n) => `
    <div class="row"><span class="row__flag row__flag--plain"></span>
      <span class="row__body"><span class="row__title">${esc(ten[n.nguoi_dung_id] || "?")}</span>
        <span class="row__sub">${esc(new Date(n.tu_luc).toLocaleString("vi-VN"))} → ${
          esc(new Date(n.den_luc).toLocaleString("vi-VN"))}${n.ly_do ? " · " + esc(n.ly_do) : ""}</span></span>
      ${sua ? `<span class="row__side"><button type="button" class="btn btn--sm btn--halt" data-lc-xoa-nghi="${esc(n.id)}">Xoá</button></span>` : ""}
    </div>`).join("") : '<p class="empty">Không ai nghỉ sắp tới.</p>';
}

/* "08:00-14:00, 18:00-22:00" → [{bat_dau, ket_thuc}]. Gõ sai thì báo, không
 * đoán: "8-14" có thể là 8:00–14:00, cũng có thể là gõ dở. */
function _docKhoang(chu, thu) {
  return chu.split(",").map((x) => x.trim()).filter(Boolean).map((x) => {
    const m = x.match(/^(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})$/);
    if (!m) throw new Error(`${THU[thu]}: «${x}» phải dạng 08:00-14:00`);
    return { thu, bat_dau: m[1], ket_thuc: m[2] };
  });
}

$("#lcNguoi")?.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-lc-ca], [data-lc-nghi]");
  if (!b) return;
  const n = (state.lichCa?.nguoi || []).find((x) => x.id === (b.dataset.lcCa || b.dataset.lcNghi));
  if (!n) return;
  try {
    if (b.dataset.lcCa) {
      const d = await hoiHop({
        tieu_de: `Xếp ca hằng tuần cho ${n.ten}`,
        phu: "Mỗi ngày một hoặc vài khoảng, cách nhau bằng dấu phẩy. Ca qua đêm ghi 22:00-06:00 ở ngày bắt đầu. Để trống cả tuần = luôn trực.",
        truong: THU.slice(1).map((t, i) => ({
          name: `t${i + 1}`, label: t, placeholder: "08:00-14:00, 18:00-22:00",
          value: n.ca.filter((c) => c.thu === i + 1).map((c) => `${c.bat_dau}-${c.ket_thuc}`).join(", "),
        })),
      });
      if (!d) return;
      const ca = [];
      for (let t = 1; t <= 7; t++) ca.push(..._docKhoang(d[`t${t}`] || "", t));
      await api(`/lich-ca/${n.id}`, { method: "PUT", body: JSON.stringify({ ca }) });
      toast(ca.length ? `Đã xếp ${ca.length} ca cho ${n.ten}.` : `${n.ten} về chế độ luôn trực.`);
    } else {
      const d = await hoiHop({
        tieu_de: `Thêm lịch nghỉ cho ${n.ten}`,
        phu: "Trong lúc nghỉ, bộ định tuyến không giao hội thoại mới cho người này. Giờ Việt Nam.",
        truong: [
          { name: "tu_luc", label: "Từ", type: "datetime-local", required: true },
          { name: "den_luc", label: "Đến", type: "datetime-local", required: true },
          { name: "ly_do", label: "Lý do", maxlength: 200, placeholder: "nghỉ phép" },
        ],
      });
      if (!d) return;
      // Ghi múi giờ TƯỜNG MINH: máy chủ từ chối giờ không múi giờ thay vì đoán.
      const vn = (v) => (v.length === 16 ? v + ":00" : v) + "+07:00";
      await api("/lich-ca/nghi", { method: "POST", body: JSON.stringify({
        nguoi_dung_id: n.id, tu_luc: vn(d.tu_luc), den_luc: vn(d.den_luc), ly_do: d.ly_do || "" }) });
      toast("Đã thêm lịch nghỉ.");
    }
    loadLichCa();
  } catch (e) { toast(e.message, true); }
});

$("#lcNghi")?.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-lc-xoa-nghi]");
  if (!b) return;
  try {
    await api(`/lich-ca/nghi/${b.dataset.lcXoaNghi}`, { method: "DELETE" });
    toast("Đã xoá lịch nghỉ.");
    loadLichCa();
  } catch (e) { toast(e.message, true); }
});

/* ---------------- Tổng quan ca trực (Công việc → tab đầu) ----------------
 * BA-CV-01: một nguồn duy nhất `/api/ca-truc/tong-quan` cho 5 khu vực:
 *   A. Ca trực của tôi  B. 4 chỉ số tổng quan  C. Hội thoại cần chú ý
 *   D. Sự cố cần chú ý  E. Nhân viên trong ca
 */
let _tqDangTai = false;

function _veCaCuaToi(ca) {
  const o = $("#caCuaToi");
  if (!o || !ca) return;
  o.hidden = false;
  o.classList.toggle("is-ngoai", ca.trang_thai === "ngoai_ca" || ca.trang_thai === "dang_nghi");
  const homNay = (ca.hom_nay || []).map((x) => `${x.bat_dau}–${x.ket_thuc}`).join(", ");
  const khung = homNay ? `Hôm nay: ${homNay}` : (ca.ca && ca.ca.length ? _tomTatCa(ca.ca) : "Chưa xếp khung giờ cố định");
  o.innerHTML = `<span class="pill ${ca.trang_thai === "trong_ca" ? "pill--auto" : ca.trang_thai === "chua_co_lich" ? "" : "pill--warn"}">${esc(ca.nhan_trang_thai || "Chưa có lịch ca")}</span> `
    + `<span>Ca trực của bạn · ${esc(khung)}</span>`;
}

function _veChiSoCa(cs) {
  const ro = $("#readout");
  if (!ro || !cs) return;
  if (typeof dongBoDemCongViec === "function") dongBoDemCongViec(cs.cong_viec_can_xu_ly || 0);
  const oHt = cs.hoi_thoai_chua_tiep_nhan !== null && cs.hoi_thoai_chua_tiep_nhan !== undefined;
  const cells = [
    oHt ? `<button type="button" class="readout__cell" data-tq-di="chua_tiep_nhan">
      <span class="readout__label">Hội thoại chưa tiếp nhận</span>
      <span class="readout__value">${cs.hoi_thoai_chua_tiep_nhan}</span>
      <span class="readout__unit">đang chờ nhận xử lý</span>
    </button>` : "",
    oHt ? `<button type="button" class="readout__cell" data-tq-di="qua_han_sla">
      <span class="readout__label">Hội thoại quá hạn SLA</span>
      <span class="readout__value">${cs.hoi_thoai_qua_han_sla || 0}</span>
      <span class="readout__unit">${cs.hoi_thoai_qua_han_sla ? "cần phản hồi ngay" : "đang đúng hạn"}</span>
    </button>` : "",
    `<button type="button" class="readout__cell" data-tq-di="cong_viec">
      <span class="readout__label">Công việc cần xử lý</span>
      <span class="readout__value">${cs.cong_viec_can_xu_ly || 0}</span>
      <span class="readout__unit">${cs.cong_viec_qua_han ? `${cs.cong_viec_qua_han} việc quá hạn` : "việc đang mở"}</span>
    </button>`,
    `<button type="button" class="readout__cell" data-tq-di="nhan_vien">
      <span class="readout__label">Nhân viên trong ca</span>
      <span class="readout__value">${cs.nhan_vien_trong_ca || 0}</span>
      <span class="readout__unit">đang trực lúc này</span>
    </button>`,
  ].filter(Boolean);
  ro.hidden = !cells.length;
  ro.innerHTML = cells.join("");
}

function _veHoiThoaiChuY(ds, tong) {
  const pn = $("#cvCanChuYPanel");
  const el = $("#cvCanChuY");
  const note = $("#cvCanChuYNote");
  const xem = $("#cvXemTatCaHt");
  if (!pn || !el) return;
  const docHt = !state.toiQuyen || state.toiQuyen.has("hoi_thoai.doc");
  pn.hidden = !docHt;
  if (!docHt) return;
  const hien = (ds || []).slice(0, 5);
  const tongSo = tong != null ? tong : hien.length;
  if (note) {
    note.textContent = tongSo > hien.length
      ? `hiện ${hien.length}/${tongSo} hội thoại ưu tiên`
      : "chưa tiếp nhận · chờ trả lời · quá hạn SLA";
  }
  if (xem) {
    xem.hidden = tongSo === 0;
    xem.textContent = tongSo > hien.length ? `Xem tất cả (${tongSo}) →` : "Xem tất cả →";
  }
  el.innerHTML = hien.length
    ? hien.map((c) => {
        const co = c.sla_qua_han ? "row__flag--halt" : "row__flag--assist";
        const tags = (c.ly_do || []).map((r) => `<span class="pill ${r === "Quá hạn SLA" ? "pill--warn" : ""}">${esc(r)}</span>`).join(" ");
        return `<button type="button" class="row" data-conv="${esc(c.id)}">
          <span class="row__flag ${co}"></span>
          <span class="row__body">
            <span class="row__title">${esc(c.khach_ten)} <span class="pill">${esc(c.kenh_nhan || c.kenh)}</span></span>
            <span class="row__sub">${tags} · ${c.phu_trach ? `Phụ trách: ${esc(c.phu_trach)}` : "Chưa có người nhận"}</span>
          </span>
          <span class="row__side">
            ${c.sla_qua_han ? '<span class="sla sla--qua">Quá hạn SLA</span>' : ""}
            <span class="row__time">${clock(c.cap_nhat_luc)}</span>
          </span>
        </button>`;
      }).join("")
    : '<p class="empty">Không có hội thoại cần chú ý.</p>';
  wireConvRows("#cvCanChuY");
}

function _veSuCo(suCo) {
  const pn = $("#cvSuCoPanel");
  const elChet = $("#dsChet");
  const elKenh = $("#dsKenhLoi");
  if (!pn || !elChet || !elKenh) return;
  const chet = (suCo?.tin_nhan_loi?.muc || []).slice(0, 5);
  const kenh = (suCo?.kenh_can_xac_thuc || []).slice(0, 5);
  const soChet = suCo?.tin_nhan_loi?.so_luong || 0;
  const soKenh = suCo?.so_kenh_can_xac_thuc != null ? suCo.so_kenh_can_xac_thuc : kenh.length;
  const tong = soChet + soKenh;
  pn.classList.toggle("is-hidden", tong === 0);
  if (!tong) {
    elChet.innerHTML = "";
    elKenh.innerHTML = "";
    return;
  }
  elChet.innerHTML = chet.length && typeof dongChet === "function" ? chet.map(dongChet).join("") : "";
  const themKenh = soKenh > kenh.length
    ? `<div class="row"><span class="row__flag"></span><span class="row__body"><span class="row__sub">Còn ${soKenh - kenh.length} kênh cần xác thực khác.</span></span><span class="row__side"><button type="button" class="btn btn--sm btn--ghost" data-mo-kenh="1">Xem tất cả (${soKenh}) →</button></span></div>`
    : "";
  elKenh.innerHTML = kenh.map((k) => `<div class="row">
    <span class="row__flag row__flag--${k.muc === "chet" ? "halt" : "assist"}"></span>
    <div class="row__main">
      <b>Kênh cần xác thực · ${esc(k.display_name || k.kenh_nhan)}</b>
      <span class="row__sub">${esc(k.kenh_nhan)} · ${esc(k.ly_do || "Cần kết nối lại")}</span>
    </div>
    <div class="row__side">
      <button type="button" class="btn btn--sm" data-mo-kenh="1">Mở Kết nối</button>
    </div>
  </div>`).join("") + themKenh;
  const note = $("#cvSuCoNote");
  if (note) {
    const phan = [];
    if (soChet) phan.push(soChet > chet.length ? `${soChet} tin lỗi gửi (hiện ${chet.length} mới nhất)` : `${soChet} tin lỗi gửi`);
    if (soKenh) phan.push(soKenh > kenh.length ? `${soKenh} kênh cần xác thực (hiện ${kenh.length})` : `${soKenh} kênh cần xác thực`);
    note.textContent = phan.join(" · ");
  }
}

function _veNhanVienCa(ds, soTrongCa) {
  const pn = $("#cvTrongCaPanel");
  const el = $("#cvTrongCa");
  const dem = $("#cvTrongCaDem");
  const nutLich = $("#cvMoLichCa");
  if (!pn || !el) return;
  pn.hidden = false;
  const trongCa = (ds || []).filter((n) => n.dang_trong_ca !== false);
  const so = soTrongCa != null ? soTrongCa : trongCa.length;
  const coLichCa = !state.toiQuyen || state.toiQuyen.has("dinh_tuyen.doc");
  if (dem) dem.textContent = so ? `${so} người đang trực` : "chưa có người trực lúc này";
  if (nutLich) nutLich.hidden = !coLichCa || !trongCa.length;
  if (!trongCa.length) {
    el.innerHTML = `<p class="empty">Hiện không có nhân viên nào trong ca.${coLichCa ? ' <button type="button" class="btn btn--sm btn--ghost" data-mo-lich-ca="1">Mở Lịch ca →</button>' : ""}</p>`;
    return;
  }
  el.innerHTML = trongCa.map((n) => {
    const mo = n.hoi_thoai_dang_mo !== null && n.hoi_thoai_dang_mo !== undefined
      ? ` · ${n.hoi_thoai_dang_mo} hội thoại đang mở`
      : "";
    return `<div class="row">
      <span class="row__flag row__flag--auto"></span>
      <span class="row__body">
        <span class="row__title">${esc(n.ten)}</span>
        <span class="row__sub">Đang trong ca${esc(mo)}</span>
      </span>
    </div>`;
  }).join("");
}

async function loadTongQuanCa() {
  if (_tqDangTai) return;
  if (state.toiQuyen && !state.toiQuyen.has("cong_viec.doc")) return;
  _tqDangTai = true;
  try {
    const r = await api("/ca-truc/tong-quan");
    _veCaCuaToi(r.ca_cua_toi);
    _veChiSoCa(r.chi_so);
    _veHoiThoaiChuY(r.hoi_thoai_can_chu_y, r.so_hoi_thoai_can_chu_y);
    _veSuCo(r.su_co);
    _veNhanVienCa(r.nhan_vien_trong_ca, r.chi_so?.nhan_vien_trong_ca);
  } catch (e) {
    const el = $("#cvCanChuY");
    if (el) el.innerHTML = `<p class="empty">Không tải được tổng quan ca: ${esc(e.message)}</p>`;
  } finally {
    _tqDangTai = false;
  }
}

$("#cvXemTatCaHt")?.addEventListener("click", () => {
  state.convFilter = "all";
  $$("#convfilter .chip").forEach((c) => c.classList.toggle("is-on", c.dataset.status === "all"));
  state.convLoc = { ...(state.convLoc || {}), kenh: "", giu: "", loai: "", sla: false, doc: "", nhanHoiThoai: [], nhanKhach: [] };
  if ($("#loc-kenh")) $("#loc-kenh").value = "";
  if ($("#loc-loai")) $("#loc-loai").value = "";
  doiMan("hoithoai");
});

$("#cvTrongCaPanel")?.addEventListener("click", (ev) => {
  if (ev.target.closest("[data-mo-lich-ca]")) doiMan("ns-lich-ca");
});

$("#readout")?.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-tq-di]");
  if (!b) return;
  const di = b.dataset.tqDi;
  if (di === "chua_tiep_nhan") {
    state.convLoc = { ...(state.convLoc || {}), kenh: "", giu: "chua_giao", loai: "", sla: false, doc: "", nhanHoiThoai: [], nhanKhach: [] };
    if ($("#loc-kenh")) $("#loc-kenh").value = "";
    if ($("#loc-loai")) $("#loc-loai").value = "";
    doiMan("hoithoai");
  } else if (di === "qua_han_sla") {
    state.convLoc = { ...(state.convLoc || {}), kenh: "", giu: "", loai: "", sla: true, doc: "", nhanHoiThoai: [], nhanKhach: [] };
    if ($("#loc-kenh")) $("#loc-kenh").value = "";
    if ($("#loc-loai")) $("#loc-loai").value = "";
    doiMan("hoithoai");
  } else if (di === "cong_viec") {
    if (typeof window.cvxMoTheoLoc === "function") {
      window.cvxMoTheoLoc("can_xu_ly");
    } else {
      doiMan("cv-danh-sach");
    }
  } else if (di === "nhan_vien") {
    $("#cvTrongCaPanel")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
});

$("#dsKenhLoi")?.addEventListener("click", (ev) => {
  if (ev.target.closest("[data-mo-kenh]")) doiMan("cc-ket-noi");
});
/* ---------------- Sổ yêu cầu của khách (Luật 91/2025, NĐ 356/2025) ---------------- */
/* Hạn và tình trạng do MÁY CHỦ tính (agent/core/yeu_cau_chu_the.py). Ở đây
 * chỉ hiện và gửi thao tác — tính hạn ở hai nơi là hai bản sự thật. */

const YC_TT = {
  qua_han: ["row__flag--halt", "QUÁ HẠN"],
  qua_han_phan_hoi: ["row__flag--halt", "quá hạn phản hồi"],
  sap_het_han: ["row__flag--assist", "sắp hết hạn"],
  dung_han: ["row__flag--auto", "trong hạn"],
  xong: ["row__flag--plain", "đã đóng"],
};

/* Hạn là 00:00 của ngày KẾ TIẾP (máy chủ tính "hết ngày"). Hiện "00:00 31-10"
 * thì người đọc tưởng còn tới sáng 31 — hiện "hết ngày 30-10" mới đúng nghĩa. */
function _han(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const vn = new Date(d.getTime() + 7 * 3600e3);
  if (vn.getUTCHours() === 0 && vn.getUTCMinutes() === 0) {
    const t = new Date(d.getTime() - 1);
    return "hết ngày " + t.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit", timeZone: "Asia/Ho_Chi_Minh" });
  }
  return _ngayGio(iso);
}

function _ngayGio(iso) {
  return iso ? new Date(iso).toLocaleString("vi-VN", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
}

async function loadYeuCauChuThe() {
  const pn = $("#ycPanel");
  if (!pn) return;
  const co = state.toiQuyen && state.toiQuyen.has("khach.pii");
  pn.hidden = !co;
  if (!co) return;
  let r;
  try { r = await api("/pdpd/yeu-cau"); } catch (e) { toast(e.message, true); return; }
  state.yeuCau = r.yeu_cau;
  const d = r.dem;
  $("#ycDem").textContent = d.qua_han || d.qua_han_phan_hoi
    ? `${d.qua_han + d.qua_han_phan_hoi} QUÁ HẠN · ${d.dang_mo} đang mở`
    : `${d.dang_mo} đang mở${d.sap_het_han ? ` · ${d.sap_het_han} sắp hết hạn` : ""}`;
  $("#ycDs").innerHTML = r.yeu_cau.length ? r.yeu_cau.map((y) => {
    const [co_, nhan] = YC_TT[y.tinh_trang] || YC_TT.dung_han;
    return `<div class="row">
      <span class="row__flag ${co_}"></span>
      <span class="row__body"><span class="row__title">${esc(y.ten_loai)} · <em>${esc(nhan)}</em></span>
        <span class="row__sub">xử lý xong <b>${esc(_han(y.han_xu_ly))}</b>${
          y.da_gia_han ? " (đã gia hạn)" : ""}${y.trang_thai === "moi"
          ? ` · phản hồi ${esc(_han(y.han_phan_hoi))}` : " · đã phản hồi"}</span>
        <span class="row__sub">nhận ${esc(_ngayGio(y.nhan_luc))}${y.noi_dung ? " · " + esc(y.noi_dung) : ""}</span></span>
      <span class="row__side">
        ${y.trang_thai === "moi" ? `<button type="button" class="btn btn--sm" data-yc-phan-hoi="${esc(y.id)}">Đã phản hồi</button>` : ""}
        ${y.da_gia_han ? "" : `<button type="button" class="btn btn--sm" data-yc-gia-han="${esc(y.id)}">Gia hạn</button>`}
        <button type="button" class="btn btn--sm btn--primary" data-yc-xong="${esc(y.id)}">Xong</button>
        <button type="button" class="btn btn--sm btn--halt" data-yc-tu-choi="${esc(y.id)}">Từ chối</button>
      </span>
    </div>`;
  }).join("") : '<p class="empty">Không có yêu cầu nào đang mở.</p>';
}

$("#ycDs")?.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-yc-phan-hoi], [data-yc-gia-han], [data-yc-xong], [data-yc-tu-choi]");
  if (!b) return;
  const id = b.dataset.ycPhanHoi || b.dataset.ycGiaHan || b.dataset.ycXong || b.dataset.ycTuChoi;
  const y = (state.yeuCau || []).find((x) => x.id === id);
  if (!y) return;
  try {
    if (b.dataset.ycPhanHoi) {
      await api(`/pdpd/yeu-cau/${id}/phan-hoi`, { method: "POST" });
      toast("Đã ghi nhận phản hồi ban đầu.");
    } else if (b.dataset.ycGiaHan) {
      const d = await hoiHop({
        tieu_de: `Gia hạn: ${y.ten_loai}`,
        phu: "Chỉ gia hạn được MỘT lần. Phải báo khách lý do gia hạn — ghi lại lý do ở đây.",
        truong: [{ name: "so_ngay", label: "Thêm bao nhiêu ngày", type: "number", min: 1, max: 20, required: true },
                 { name: "ly_do", label: "Lý do (đã báo khách)", required: true, maxlength: 300 }],
      });
      if (!d) return;
      await api(`/pdpd/yeu-cau/${id}/gia-han`, { method: "POST",
        body: JSON.stringify({ so_ngay: Number(d.so_ngay), ly_do: d.ly_do }) });
      toast("Đã gia hạn.");
    } else {
      const tu_choi = !!b.dataset.ycTuChoi;
      const d = await hoiHop({
        tieu_de: tu_choi ? `Từ chối: ${y.ten_loai}` : `Đóng: ${y.ten_loai}`,
        phu: tu_choi
          ? "Chỉ từ chối khi luật cho phép (Luật 91/2025 Điều 14 khoản 2, Điều 19) — ví dụ đơn hàng phải giữ làm chứng từ kế toán. Ghi căn cứ."
          : "Ghi ngắn đã làm gì. Yêu cầu xoá thực hiện ở khung «Dữ liệu cá nhân» bên dưới sẽ tự đóng ở đây.",
        truong: [{ name: "ket_qua", label: tu_choi ? "Căn cứ từ chối" : "Đã làm gì", required: tu_choi, maxlength: 500 }],
        nut: tu_choi ? "Từ chối" : "Đóng", nguy_hiem: tu_choi,
      });
      if (!d) return;
      await api(`/pdpd/yeu-cau/${id}/dong`, { method: "POST",
        body: JSON.stringify({ ket_qua: d.ket_qua || "", tu_choi }) });
      toast(tu_choi ? "Đã ghi từ chối." : "Đã đóng yêu cầu.");
    }
    loadYeuCauChuThe();
  } catch (e) { toast(e.message, true); }
});

$("#ycForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const v = f.nhan_luc.value;
  const body = {
    loai: f.loai.value, kenh_nhan: f.kenh_nhan.value, sdt: f.sdt.value.trim(),
    noi_dung: f.noi_dung.value.trim(), co_ben_thu_ba: f.co_ben_thu_ba.checked,
    // Giờ Việt Nam TƯỜNG MINH — máy chủ không đoán múi giờ.
    nhan_luc: v ? (v.length === 16 ? v + ":00" : v) + "+07:00" : null,
  };
  try {
    const y = await api("/pdpd/yeu-cau", { method: "POST", body: JSON.stringify(body) });
    toast(y.tinh_trang === "qua_han" || y.tinh_trang === "qua_han_phan_hoi"
      ? "Đã ghi — yêu cầu này ĐÃ QUÁ HẠN theo ngày khách gửi. Xử lý ngay."
      : `Đã ghi. Phải xử lý xong ${_han(y.han_xu_ly)}.`, y.tinh_trang.startsWith("qua_han"));
    f.reset();
    loadYeuCauChuThe();
  } catch (e) { toast(e.message, true); }
});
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
 * cần xử lý; hoạt động mà có cảnh báo (token sắp hết, chưa thấy tin nào về)
 * thì có. */
function knCanXuLy(k) {
  return ["loi", "can_xac_thuc", "chua_ket_noi"].includes(k.trang_thai) || Boolean(k.canh_bao);
}

async function loadSucKhoeKenh() {
  let d;
  try {
    d = await api("/channel-accounts/suc-khoe-tong");
  } catch (e) {
    knVe($("#kn-suckhoe"), `<p class="empty">Không tải được tình trạng kết nối: ${esc(e.message)}</p>`);
    return;
  }
  state.knDangNhap = d.dang_nhap || {};
  state.knNhanTT = d.nhan_trang_thai || {};
  state.knSucKhoe = Object.fromEntries(d.kenh.map((k) => [k.id, k]));

  /* Điều kiện chung thu gọn khi đã đủ: ba dòng xanh mỗi lần mở màn là ba
     dòng người ta học cách bỏ qua — và rồi bỏ qua luôn lúc nó đỏ. */
  const dat = d.dieu_kien.filter((k) => k.muc === "xanh").length;
  knVe($("#kn-dieukien"), `<details data-kn-mo="dieukien"${knMo("dieukien", dat < d.dieu_kien.length)}>
    <summary class="panel__head">Điều kiện chung <span class="panel__note">${dat}/${d.dieu_kien.length} đạt</span></summary>
    ${d.dieu_kien.map((k) => `<div class="kn-dk"><span class="kn-cham kn-cham--${esc(k.muc)}" aria-hidden="true"></span>
      <b>${esc(k.ten)}</b><span>${esc(k.viec)}</span></div>`).join("")}</details>`);

  /* Nút đăng nhập mà ứng dụng chưa khai thì bấm vào chỉ ra một lỗi 503 —
     khoá sẵn và nói lý do ngay trên thẻ. */
  const meta = $('[data-noi="meta"]'), zoa = $('[data-noi="zalo_oa"]');
  if (meta) { meta.disabled = !state.knDangNhap.meta; meta.title = meta.disabled ? "Chưa khai ứng dụng Meta trong .env" : ""; }
  if (zoa) { zoa.disabled = !state.knDangNhap.zalo_oa; zoa.title = zoa.disabled ? "Chưa khai ứng dụng Zalo OA trong .env" : ""; }

  const dem = d.dem_trang_thai || {};
  const canXuLy = d.kenh.filter(knCanXuLy);
  $("#kn-dem").textContent = Object.entries(dem).filter(([, n]) => n)
    .map(([tt, n]) => `${n} ${String(state.knNhanTT[tt] || tt).toLowerCase()}`).join(" · ");
  const nav = $("#kn-nav-dem");
  if (nav) { nav.textContent = canXuLy.length ? String(canXuLy.length) : ""; nav.hidden = !canXuLy.length; }

  /* "Cần xử lý" chỉ là HÀNG ĐỢI việc — tên, việc cần làm, một nút — không
     phải bản sao thứ hai của danh sách tài khoản (UX-08-02). Chi tiết ở
     đúng dòng tài khoản bên dưới; nút "Xem" đưa tới đó. */
  knVe($("#kn-suckhoe"), !d.kenh.length
    ? '<p class="empty">Chưa nối kênh nào — bắt đầu ở mục Nối kênh mới bên dưới.</p>'
    : !canXuLy.length
      ? '<p class="knh-tot">✓ Mọi tài khoản đang hoạt động bình thường.</p>'
      : canXuLy.map((k) => `<div class="kn-dong knh-can">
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
}

/* Đưa mắt tới đúng dòng tài khoản và mở phần Quản lý của nó. */
function knDenTaiKhoan(id) {
  knChonPhan("kenh");
  const dong = document.getElementById("kn-tk-" + id);
  if (!dong) return;
  dong.closest(".channel-card__body")?.classList.remove("is-thu-gon");
  const ql = dong.querySelector(".knh-quanly");
  if (ql) ql.open = true;
  dong.scrollIntoView({ behavior: "smooth", block: "center" });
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

/* "Thêm tài khoản" mở mục Nối kênh mới — đường một-nút — chứ không mở thẳng
 * form dán token: form ấy là đường phụ, chỉ khi không đăng nhập được. */
$("#connection-add-toggle")?.addEventListener("click", () => {
  knChonPhan("kenh");
  const moi = $("#kn-moi");
  if (moi) { moi.open = true; moi.scrollIntoView({ behavior: "smooth", block: "start" }); }
});
$("#kn-nhap-tay-mo")?.addEventListener("click", () => {
  const f = $("#connection-create");
  f.classList.toggle("is-hidden");
  if (!f.classList.contains("is-hidden")) f.scrollIntoView({ behavior: "smooth", block: "start" });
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
  $("#kn-ketqua").innerHTML = `<div class="kn-ma">
      <code id="kn-ma-nhung">${esc(ma)}</code>
      <button type="button" class="btn btn--sm btn--primary" id="kn-chep">Sao chép</button></div>
    <p class="row__sub">Dán đoạn này vào cuối trang của <b>${esc(goc)}</b> (trước thẻ &lt;/body&gt;).
      Khách mở website sẽ thấy khung chat; tin vào hộp thư chung.</p>`;
  $("#kn-chep").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(ma); toast("Đã sao chép mã nhúng."); }
    catch { toast("Trình duyệt chặn sao chép — bôi đen đoạn mã rồi Ctrl+C.", true); }
  });
  toast("Đã tạo kênh website.");
}

async function knNoiZaloCaNhan() {
  const d = await hoiHop({
    tieu_de: "Nối Zalo cá nhân",
    phu: "Zalo không có API chính thức cho tài khoản cá nhân — Zalo có thể khoá nick dùng cách này. Kênh bền lâu dài là Zalo OA.",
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

$$("[data-noi]").forEach((b) => b.addEventListener("click", async () => {
  const kenh = b.dataset.noi;
  try {
    if (kenh === "meta") { $("#btn-oauth-meta")?.click(); return; }
    if (kenh === "zalo_oa") { $("#btn-oauth-zalo-oa")?.click(); return; }
    if (kenh === "webchat") { await knNoiWebsite(); }
    else if (kenh === "zalo_personal") { await knNoiZaloCaNhan(); }
    else if (kenh === "whatsapp") {
      $("#connection-create").classList.remove("is-hidden");
      const chon = $('#connectionform [name="channel"]');
      chon.value = "whatsapp";
      veFormKenh("whatsapp");
      $("#nhap-tay")?.setAttribute("open", "");
      chon.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    await loadSucKhoeKenh();
    await loadKetNoi();
  } catch (e) {
    toast(e.message, true);
  }
}));
/* ---------------- danh sách tài khoản kênh (hợp nhất) ----------------
 *
 * Tách khỏi 10-vong-lam-moi.js (quá 1000 dòng).
 *
 * MỘT CHỖ CHO MỖI TÀI KHOẢN (UX-08-02, UX-20-02)
 * ----------------------------------------------
 * Trước đây cùng một tài khoản hiện ở BA nơi: "Sức khoẻ kênh", lưới tài
 * khoản, và "Kênh nhắn tin (plugin)" ở cuối trang — ba nhãn trạng thái khác
 * nhau ("Sẵn sàng", chấm đỏ, "Kết nối thành công") cho cùng một thứ. Người
 * vận hành tin nhãn to nhất, và nhãn to nhất là nhãn sai (UX-20-01).
 *
 * Nay mỗi tài khoản là MỘT dòng: một trạng thái (máy chủ suy từ sức khoẻ
 * thật — agent/omnichannel/suc_khoe_kenh.py `trang_thai_ket_noi`), một câu
 * việc cần làm, một nút chính. Mọi thứ khác — thao tác chia theo mục đích,
 * mã kỹ thuật, webhook — nằm trong "Quản lý" / "Chi tiết nâng cao", đóng sẵn.
 */

/* Số tài khoản hiện sẵn trước khi thu gọn.
 *
 * Một tài khoản Facebook có thể quản lý hàng chục Trang. Đổ hết ra màn hình
 * thì mọi kênh khác — Zalo, Webchat — bị đẩy xuống dưới tầm nhìn, và người
 * trực phải cuộn rất lâu mới thấy thứ mình cần.
 *
 * Năm là đủ để thấy kênh có gì mà không nuốt mất cả trang. */
const SO_HIEN_SAN = 5;

const KENH_META = ["facebook", "instagram", "whatsapp"];
const KENH_KET_NOI = ["zalo_personal", "zalo_oa", "facebook", "instagram", "whatsapp", "webchat"];

/*
 * URL callback theo KÊNH, không theo từng tài khoản.
 *
 * Meta chỉ cho khai MỘT callback URL cho mỗi app, và hệ thống đã có đường
 * dùng chung `/webhook/native/meta` tự phân phát tin về đúng Trang. Hiện một
 * URL riêng cho mỗi Trang là dựng ra 26 địa chỉ mà không ai cần tới — tệ hơn
 * là rối: người dùng tưởng phải khai 26 lần bên Meta rồi bỏ dở.
 */
function callbackTheoKenh(channel) {
  if (KENH_META.includes(channel)) return `${goc_cong_khai()}/webhook/native/meta`;
  if (channel === "zalo_personal") return `${goc_cong_khai()}/webhook/native/zalo-personal`;
  /* Zalo OA KHÔNG dùng đường chung: mỗi OA có secret key riêng, nên phải
     biết OA nào TRƯỚC khi kiểm được chữ ký. URL vì thế mang account_id, và
     phải dựng ở `connectionCallback` nơi có đối tượng account. */
  return "";
}

function connectionCallback(account) {
  // Kênh Meta dùng đường chung -> không hiện gì ở dòng tài khoản.
  if (KENH_META.includes(account.channel)) return "";
  if (account.channel === "zalo_oa") {
    return `${goc_cong_khai()}/webhook/native/zalo-oa/${account.id}`;
  }
  return callbackTheoKenh(account.channel);
}

/* Thứ tự hiện tài khoản trong một kênh. Số nhỏ lên trên.
 *
 * Người trực mở màn hình này để hỏi "kênh của mình có sống không" — câu trả
 * lời phải nằm ở dòng đầu, không phải dòng thứ mười chín.
 *
 * `degraded` và `reauth_required` xếp ngay sau `active` chứ KHÔNG xuống dưới
 * `pending`: chúng là Trang đã từng chạy rồi hỏng, tức đang mất tin của
 * khách NGAY LÚC NÀY. Chôn chúng dưới hai mươi Trang chưa dùng bao giờ là
 * giấu đúng thứ cần xử lý gấp nhất.
 *
 * `pending` chưa bao giờ nhận tin nên chưa mất gì. `disabled` là người ta chủ
 * động tắt — không cần chiếm chỗ trên cùng.
 */
const UU_TIEN_TRANG_THAI = {
  active: 0, degraded: 1, reauth_required: 2, pending: 3, disabled: 4,
};

/* Nhãn của `status` THÔ — chỉ còn dùng ở "Lần kiểm gần nhất" (02-van-hanh.js)
 * và trong Chi tiết nâng cao. Nhãn người vận hành thấy trên dòng là trạng
 * thái hợp nhất từ máy chủ. */
const ACCOUNT_STATUS_LABEL = {
  pending: "Chờ xác minh", active: "Sẵn sàng", degraded: "Gián đoạn",
  reauth_required: "Cần đăng nhập lại", disabled: "Đã tạm ngắt",
};

/* Chỉ dùng khi vòng sức khoẻ CHƯA về (lần vẽ đầu tiên): luật thật nằm ở máy
 * chủ, bảng này chỉ để dòng không trống trong một nhịp. Trạng thái lạ rơi về
 * "loi" như máy chủ — xanh giả nguy hiểm hơn đỏ giả. */
const KN_TT_TAM = { active: "hoat_dong", pending: "chua_ket_noi", degraded: "loi",
  reauth_required: "can_xac_thuc", disabled: "tam_ngat" };

function htmlToken(token) {
  return `<code class="token-hien">${esc(token)}</code>`
    + '<button type="button" class="btn btn--sm" data-copytoken>Chép</button>';
}

/* Verify token đã bấm xem của một kênh, nếu còn trong hạn một phút.
 *
 * Thẻ kênh dựng lại innerHTML mỗi 6 giây; trước đây chuỗi vừa hiện bị xoá
 * trước khi người ta kịp chép sang Meta — bấm "Xem" mà không thấy gì lâu
 * quá vài giây, tưởng nút hỏng. */
function oTokenDaHien(kenh) {
  const t = (state.tokenHien || {})[kenh];
  if (!t) return "";
  if (Date.now() > t.het) { delete state.tokenHien[kenh]; return ""; }
  return htmlToken(t.token);
}

/* Uỷ quyền: nút Chép nằm trong ô bị dựng lại mỗi vòng, gắn trực tiếp là
   mất listener sau 6 giây. */
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-copytoken]");
  if (!b) return;
  const chuoi = b.closest(".token-slot")?.querySelector(".token-hien")?.textContent || "";
  try {
    await navigator.clipboard.writeText(chuoi);
    toast("Đã chép. Dán vào ô \"Xác minh mã\" bên Meta.");
  } catch {
    // Trình duyệt chặn clipboard khi trang không chạy HTTPS —
    // chuỗi vẫn hiện trên màn hình nên người dùng bôi đen chép tay.
    toast("Không chép tự động được. Bôi đen chuỗi rồi chép tay.", true);
  }
});

/* Mã lỗi một mình KHÔNG hành động được.
 *
 * `provider.unreachable` đúng cho cả "sidecar chưa bật" lẫn "mạng chết"
 * lẫn "token hết hạn" — ba việc phải làm hoàn toàn khác nhau. Máy chủ trả
 * kèm `detail.ly_do`; giao diện ghép lý do + gợi ý, mã để CUỐI trong ngoặc
 * (UX-20-05): người đọc thấy lời trước, mã vẫn còn để tra cứu và nhắn cho
 * người khác.
 *
 * Ở CẤP TỆP, không lồng trong loadKetNoi như trước: form thêm kênh
 * (10-vong-lam-moi.js) và nút Sức khoẻ kênh (18-ket-noi-kenh.js) gọi nó từ
 * ngoài, và hàm lồng thì ở ngoài là ReferenceError — người dùng thấy
 * "lyDoKetNoi is not defined" thay cho lý do. */
const GOI_Y_LOI = {
  "provider.unreachable": "Không liên lạc được với nền tảng — kiểm tra dịch vụ trung gian (sidecar) đã chạy chưa.",
  "provider.unauthorized": "Nền tảng từ chối thông tin đăng nhập — token sai hoặc đã hết hạn, hãy kết nối lại.",
  "provider.rejected": "Nền tảng từ chối yêu cầu — xem lý do ở trên.",
  "provider.invalid_response": "Nền tảng trả về dữ liệu không đọc được — thử lại sau ít phút.",
  "provider.token_expired": "Token đã hết hạn — đăng nhập lại để gia hạn.",
  "provider.not_connected": "Tài khoản chưa đăng nhập — hoàn tất bước Quét QR / Đăng nhập.",
};

function lyDoKetNoi(kq) {
  const ma = kq && kq.code;
  const ly_do = kq && kq.detail && kq.detail.ly_do;
  const cau = [GOI_Y_LOI[ma], ly_do].filter(Boolean).join(" — ") || "Nền tảng chưa xác nhận kết nối.";
  return ma ? `${cau} (mã: ${ma})` : cau;
}

/* ---------------- trạng thái mở/đóng sống qua vòng làm mới ----------------
 *
 * Lưới dựng lại innerHTML khi dữ liệu đổi; `<details>` người dùng vừa mở mà
 * đóng sập sau vài giây là lý do người ta thôi bấm. Nhớ theo khoá
 * `data-kn-mo`, ghi bằng sự kiện `toggle` (không nổi bọt -> bắt ở pha capture). */
function knMo(khoa, macDinh = false) {
  const m = (state.knMo || {})[khoa];
  return (m === undefined ? macDinh : m) ? " open" : "";
}
document.addEventListener("toggle", (e) => {
  const d = e.target;
  if (!(d instanceof HTMLDetailsElement) || !d.dataset.knMo) return;
  state.knMo = state.knMo || {};
  state.knMo[d.dataset.knMo] = d.open;
}, true);

/* Trạng thái hợp nhất của một tài khoản: của máy chủ nếu vòng sức khoẻ đã về. */
function knTrangThai(account) {
  const h = (state.knSucKhoe || {})[account.id];
  if (h && h.trang_thai) return h;
  const tt = KN_TT_TAM[account.status] || "loi";
  return { trang_thai: tt, nhan_trang_thai: (state.knNhanTT || {})[tt] || ACCOUNT_STATUS_LABEL[account.status] || tt,
    viec: account.ly_do_hong || "", hanh_dong: "", canh_bao: false, giai_thich: null };
}

function knPillTT(h) {
  return `<span class="knh-tt knh-tt--${esc(h.trang_thai)}">${esc(h.nhan_trang_thai)}</span>${
    h.canh_bao ? ' <span class="knh-tt knh-tt--canh-bao">Cần để ý</span>' : ""}`;
}

/* Câu "việc cần làm" của sức khoẻ — trừ khi nó chính là lý do THÔ của nền
 * tảng (kiểu "ECONNREFUSED <địa chỉ sidecar>"): khi ấy lời giải thích đã nói thay,
 * còn bản thô nằm ở Chi tiết nâng cao (UX-20-05). */
function knViecDeDoc(h) {
  const g = h.giai_thich;
  if (g && g.ly_do_goc && String(h.viec || "").trim() === g.ly_do_goc) return "";
  return h.viec || "";
}

/* Lỗi = chuyện gì + vì sao + làm gì; mã thô xuống Chi tiết nâng cao. */
function knLoiDeDoc(g) {
  if (!g) return "";
  return `<div class="knh-loi" role="note"><b>${esc(g.tieu_de)}</b>
    <span><em>Nguyên nhân:</em> ${esc(g.nguyen_nhan)}</span>
    <span><em>Cách xử lý:</em> ${esc(g.cach_sua)}</span></div>`;
}

/* Nhóm nút theo MỤC ĐÍCH (UX-08-05, UX-20-06): người bấm biết trước nút ấy
 * làm gì và ảnh hưởng tới đâu, không phải đoán từ một hàng sáu nút giống nhau. */
function knNhomNut(ten, ghi, nut, nguyHiem = false) {
  if (!nut.trim()) return "";
  return `<div class="knh-nhom${nguyHiem ? " knh-nhom--nguy" : ""}">
    <span class="knh-nhom__ten">${esc(ten)}</span>
    <div class="knh-nhom__nut">${nut}</div>
    <p class="knh-nhom__ghi">${esc(ghi)}</p></div>`;
}

function knNangCaoTaiKhoan(account, h, t) {
  const g = h.giai_thich;
  const callback = connectionCallback(account);
  const dong = [
    ["Mã trạng thái", `<code>${esc(account.status)}</code> (${esc(ACCOUNT_STATUS_LABEL[account.status] || account.status)})`],
    g ? ["Mã lỗi", `<code>${esc(g.ma)}</code>`] : null,
    g && g.ly_do_goc ? ["Lý do gốc từ nền tảng", esc(g.ly_do_goc)] : null,
    ["ID trên nền tảng", esc(account.external_account_id || "chưa có")],
    callback ? ["Callback URL", `<code class="callback">${esc(callback)}</code>`] : null,
    t && t.url_webhook ? ["Webhook", `<code class="callback">${esc(t.url_webhook)}</code>`] : null,
    t ? ["Xác minh gần nhất", t.kiem ? `${esc(knttLuc(t.kiem.luc))} · <code>${esc(t.kiem.code || "")}</code>${
      t.kiem.ly_do ? " — " + esc(t.kiem.ly_do) : ""}` : "Chưa xác minh lần nào."] : null,
    t ? ["Webhook nhận vào", knttThongKe(t.webhook)] : null,
  ].filter(Boolean);
  const lsWh = (state.knLsWh || {})[account.id] || "";
  return `<details class="knh-nangcao" data-kn-mo="nc:${esc(account.id)}"${knMo("nc:" + account.id)}>
    <summary>Chi tiết nâng cao</summary>
    <dl class="knh-dl">${dong.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>
    ${t ? `<div class="rowbtns"><button type="button" class="btn btn--sm btn--ghost" data-kntt-lstk="${esc(account.id)}">Lịch sử webhook</button></div>
      <div class="kntt-lstk">${lsWh}</div>` : ""}
  </details>`;
}

function knDongTaiKhoan(account) {
  const _q = (q) => (typeof coQuyen === "function" ? coQuyen(q) : true);
  const h = knTrangThai(account);
  const tt = h.trang_thai;
  const t = (state.knttTk || {})[account.id];
  const tat = account.status === "disabled";
  const suaKenh = _q("kenh.sua");
  const noiKenh = _q("kenh.noi");
  const dieuKhienAi = _q("agent.dieu_khien");
  const suaCauHinh = _q("cau_hinh.sua");
  const quyenNutChinh = h.hanh_dong === "quet_qr" ? noiKenh
    : h.hanh_dong === "xem_webhook" ? true : suaKenh;
  const nutChinh = h.hanh_dong && KN_NUT[h.hanh_dong] && quyenNutChinh
    ? `<button type="button" class="btn btn--sm${["loi", "can_xac_thuc"].includes(tt) ? " btn--primary" : ""}"
         data-kn-lam="${esc(h.hanh_dong)}" data-kn-id="${esc(account.id)}">${esc(KN_NUT[h.hanh_dong])}</button>` : "";
  const fb = suaCauHinh && t && t.an_binh_luan_co_sdt
    ? `<label class="field kntt-fb"><span>Tự ẩn bình luận có số điện thoại</span>
        <select data-kntt-fb="${esc(account.id)}">
          <option value="chung"${t.an_binh_luan_co_sdt.rieng ? "" : " selected"}>Theo cấu hình chung (đang ${
            t.an_binh_luan_co_sdt.chung === "bat" ? "bật" : "tắt"})</option>
          <option value="bat"${t.an_binh_luan_co_sdt.rieng === "bat" ? " selected" : ""}>Bật cho Trang này</option>
          <option value="tat"${t.an_binh_luan_co_sdt.rieng === "tat" ? " selected" : ""}>Tắt cho Trang này</option>
        </select></label>` : "";
  const nhom = [
    knNhomNut("Kết nối", "Đăng nhập hoặc làm mới phiên với nền tảng.", [
      noiKenh && account.channel === "zalo_personal" ? `<button type="button" class="btn btn--sm" data-qr="${account.id}" data-dang-chay="${account.status === "active" ? "1" : "0"}">Quét QR</button>` : "",
      suaKenh && ["facebook", "instagram"].includes(account.channel) && account.status === "pending"
        ? `<button type="button" class="btn btn--sm" data-subwebhook="${account.id}">Nhận tin</button>` : "",
    ].join("")),
    knNhomNut("Kiểm tra", "Chỉ hỏi nền tảng và ghi kết quả — không đổi cấu hình.", [
      suaKenh && !tat ? `<button type="button" class="btn btn--sm" data-verify="${account.id}">Kiểm tra kết nối</button>` : "",
      `<button type="button" class="btn btn--sm btn--ghost" data-health="${account.id}">Lần kiểm gần nhất</button>`,
      `<button type="button" class="btn btn--sm btn--ghost" data-kn-dtg="${esc(account.id)}">Dòng thời gian</button>`,
    ].join("")),
    dieuKhienAi ? knNhomNut("Điều khiển AI", "Bật/tắt AI trả lời riêng tài khoản này. Tin khách vẫn vào, tắt thì chuyển cho người.", [
      `<button type="button" class="btn btn--sm" data-agentbat="${account.id}"
        data-bat="${account.agent_bat === false ? "1" : "0"}">${account.agent_bat === false ? "Bật AI" : "Tắt AI"}</button>`,
      hoSoAgent.ds.length ? `<select class="hsa-chon" data-hsagan="${account.id}"
        title="Hồ sơ agent trả lời kênh này" aria-label="Hồ sơ agent cho ${esc(account.display_name)}">
        <option value="">Hồ sơ mặc định</option>
        ${hoSoAgent.ds.map((x) => `<option value="${esc(x.id)}"${x.id === account.agent_ho_so_id ? " selected" : ""}>${esc(x.ten)}</option>`).join("")}
      </select>` : "",
    ].join("")) : "",
    fb ? knNhomNut("Tuỳ chọn Trang", "Áp dụng riêng cho Trang này.", fb) : "",
    suaKenh ? knNhomNut("Quản lý tài khoản", "Tạm ngắt: ngừng nhận và gửi tin, giữ dữ liệu. Xoá: vĩnh viễn, chỉ khi chưa có hội thoại.", [
      tat ? `<button type="button" class="btn btn--sm" data-kn-lam="bat_lai" data-kn-id="${esc(account.id)}">Bật lại</button>`
        : `<button type="button" class="btn btn--sm" data-disable="${account.id}" data-ten-tk="${esc(account.display_name)}">Tạm ngắt</button>`,
      `<button type="button" class="btn btn--sm btn--halt" data-xoa-tk="${account.id}"
        data-ten-tk="${esc(account.display_name)}">Xoá</button>`,
    ].join(""), true) : "",
  ].join("");
  return `<article class="account-line knh-tk knh-tk--${esc(tt)}" id="kn-tk-${esc(account.id)}">
    <span class="health-dot knh-cham knh-cham--${esc(tt)}" aria-hidden="true"></span>
    <div class="knh-tk__than">
      <div class="knh-tk__dau"><b>${esc(account.display_name)}</b> ${knPillTT(h)}${account.agent_bat === false
        /* Kênh đang TẮT AI phải nhìn thấy được ngay trên dòng: không hiện thì
           "vì sao kênh này không ai trả lời tự động" là câu hỏi không có chỗ
           nào trả lời — người ta đi kiểm token, kiểm sidecar, kiểm mạng. */
        ? ` <span class="knh-tt knh-tt--ai-tat" title="${esc(account.agent_tat_ly_do || "không ghi lý do")}">AI đang tắt</span>` : ""}</div>
      ${knViecDeDoc(h) ? `<small class="knh-tk__viec">${esc(knViecDeDoc(h))}</small>` : ""}
      ${tt === "hoat_dong" && !h.canh_bao ? "" : knLoiDeDoc(h.giai_thich)}
    </div>
    <div class="knh-tk__chinh">${nutChinh}</div>
    <details class="knh-quanly" data-kn-mo="tk:${esc(account.id)}"${knMo("tk:" + account.id)}>
      <summary>Quản lý tài khoản</summary>
      <div class="knh-nhom-ds">${nhom}</div>
      <div class="token-slot" data-tokenslot="${account.id}">${
      /* Kết quả "Lần kiểm gần nhất" phải SỐNG QUA vòng làm mới 6 giây. */
      (state.sucKhoeKenh || {})[account.id] || ""}</div>
      ${knNangCaoTaiKhoan(account, h, t)}
    </details>
  </article>`;
}

/* "Khả năng được nền tảng hỗ trợ" — tách hẳn khỏi trạng thái (MD-UX-20-02):
 * dải huy hiệu ✓ xanh từng bị đọc thành "tài khoản của tôi gửi ảnh được",
 * trong khi đó là khả năng của ADAPTER, đúng cả khi tài khoản đang lỗi. */
function knKhaNang(p) {
  if (!p || !p.kha_nang || !p.kha_nang.length) return "";
  const co = p.kha_nang.filter((k) => k.co).length;
  return `<details class="knh-khanang" data-kn-mo="kn:${esc(p.ma)}"${knMo("kn:" + p.ma)}>
    <summary>Khả năng được nền tảng hỗ trợ <span class="hint">${co}/${p.kha_nang.length}</span></summary>
    <p class="knh-ghi">Đây là khả năng của nền tảng, KHÔNG phải trạng thái tài khoản — tài khoản chỉ dùng được
      khi ở trạng thái <b>Hoạt động</b>.</p>
    <ul class="knh-khanang__ds">${p.kha_nang.map((k) => `<li class="${k.co ? "is-co" : "is-khong"}"
      aria-label="${esc(k.nhan)}: ${k.co ? "có" : "chưa hỗ trợ"}"><span aria-hidden="true">${k.co ? "✓" : "—"}</span> ${esc(k.nhan)}</li>`).join("")}</ul>
  </details>`;
}

function knNangCaoKenh(channel, items, p) {
  const url = callbackTheoKenh(channel);
  const wh = p && p.webhook;
  const meta = KENH_META.includes(channel) && items.length;
  if (!url && !wh && !meta) return "";
  return `<details class="knh-nangcao" data-kn-mo="nck:${esc(channel)}"${knMo("nck:" + channel)}>
    <summary>Chi tiết nâng cao của kênh (webhook)</summary>
    ${url ? `<p class="row__sub">Callback URL — khai đúng MỘT lần bên nền tảng:</p>
      <code class="callback" title="Khai đúng MỘT lần bên nhà cung cấp">${esc(url)}</code>` : ""}
    ${meta && (typeof coQuyen !== "function" || coQuyen("kenh.sua")) ? `<div class="rowbtns"><button type="button" class="btn btn--sm" data-verifytoken-kenh="${items[0].id}">Xem verify token</button></div>
      <div class="token-slot" data-tokenslot-kenh="${esc(channel)}">${oTokenDaHien(channel)}</div>` : ""}
    ${wh ? `<p class="row__sub">${esc(wh.xac_minh)}</p>
      <p class="row__sub">Sự kiện: ${(wh.su_kien || []).map(esc).join(", ")}</p>
      ${knttThongKe(wh.thong_ke)}` : ""}
  </details>`;
}

/* Kênh CHƯA có tài khoản: một dòng gọn kèm hướng dẫn và nút nối (UX-20-04),
 * không phải một thẻ to chỉ để nói "Chưa kết nối tài khoản nào". */
const KN_NOI_THEO_KENH = { facebook: "meta", instagram: "meta", zalo_oa: "zalo_oa",
  zalo_personal: "zalo_personal", webchat: "webchat", whatsapp: "whatsapp" };
const KN_GOI_Y_NOI = {
  facebook: "Đăng nhập Facebook, chọn Trang.",
  instagram: "Nối cùng Trang Facebook đã liên kết Instagram Business.",
  zalo_oa: "Đăng nhập Zalo, chọn OA — kênh chính thức.",
  zalo_personal: "Đặt tên rồi quét QR bằng app Zalo.",
  webchat: "Nhập địa chỉ website, dán một đoạn mã.",
  whatsapp: "Nhập Phone number ID và token từ Meta.",
};

function knKenhChuaNoi(ds) {
  if (!ds.length) return "";
  const dn = state.knDangNhap || {};
  return `<section class="knh-chua-noi" aria-label="Kênh chưa kết nối">
    <h3 class="knh-chua-noi__dau">Kênh chưa kết nối <span class="hint">nối khi cần — chưa có tài khoản nào</span></h3>
    <ul class="knh-chua-noi__ds">${ds.map((ch) => {
      const noi = KN_NOI_THEO_KENH[ch];
      const khoa = (noi === "meta" && dn.meta === false) || (noi === "zalo_oa" && dn.zalo_oa === false);
      const vi = noi === "meta" ? "Chưa khai ứng dụng Meta trong .env" : "Chưa khai ứng dụng Zalo OA trong .env";
      return `<li>${srcBadge(ch)}<span class="knh-chua-noi__goi-y">${esc(KN_GOI_Y_NOI[ch] || "")}${
        khoa ? ` <em class="hint">${esc(vi)}.</em>` : ""}</span>
        ${(typeof coQuyen !== "function" || coQuyen("kenh.sua")) ? `<button type="button" class="btn btn--sm" data-kn-noi-nhanh="${esc(noi)}"${khoa ? ` disabled title="${esc(vi)}"` : ""}>Kết nối</button>` : ""}</li>`;
    }).join("")}</ul>
  </section>`;
}

async function loadKetNoi() {
  const suaKenh = typeof coQuyen !== "function" || coQuyen("kenh.sua");
  const nutThem = $("#connection-add-toggle");
  if (nutThem) nutThem.hidden = !suaKenh;
  const accounts = await api("/channel-accounts");
  const grouped = Object.fromEntries(Object.keys(CHANNEL_LABEL).map((key) => [key, []]));
  accounts.forEach((account) => (grouped[account.channel] ||= []).push(account));

  /* Sắp xếp mỗi kênh: đang chạy lên đầu, hỏng ngay sau, chưa nối xuống dưới.
   *
   * Tiêu chí phụ là TÊN, và nó bắt buộc: không có nó thì hai Trang cùng
   * trạng thái đổi chỗ nhau mỗi lần làm mới (6 giây một lần), và mắt người
   * trực phải tìm lại từ đầu mỗi lượt. */
  Object.values(grouped).forEach((ds) => ds.sort((a, b) => {
    const ua = UU_TIEN_TRANG_THAI[a.status] ?? 9;
    const ub = UU_TIEN_TRANG_THAI[b.status] ?? 9;
    if (ua !== ub) return ua - ub;
    return String(a.display_name || "").localeCompare(String(b.display_name || ""), "vi");
  }));
  const coTk = KENH_KET_NOI.filter((ch) => (grouped[ch] || []).length);
  const chuaNoi = KENH_KET_NOI.filter((ch) => !(grouped[ch] || []).length);
  const html = coTk.map((channel) => {
    const items = grouped[channel];
    const p = ((state.knttKenh || {}).theoKenh || {})[channel];
    const cho_xac_minh = items.filter((a) => a.status === "pending").length;
    const dem = {};
    items.forEach((a) => { const tt = knTrangThai(a).trang_thai; dem[tt] = (dem[tt] || 0) + 1; });
    const tomTat = Object.entries(dem).map(([tt, n]) =>
      `${n} ${((state.knNhanTT || {})[tt] || tt).toLowerCase()}`).join(" · ");
    /* Việc CHUNG của cả kênh gom lên đây, không nhân lên theo số tài khoản:
     * một nút đăng ký webhook hàng loạt là thứ cần thấy ngay; URL callback và
     * verify token là chi tiết kỹ thuật, nằm trong phần nâng cao. */
    const viecChung = suaKenh && KENH_META.includes(channel) && cho_xac_minh
      ? `<div class="channel-card__chung"><span class="row__sub">${cho_xac_minh} Trang chưa bật nhận tin.</span>
          <span class="channel-card__actions"><button type="button" class="btn btn--sm btn--go" data-subwebhook-all="${channel}">Nhận tin cho tất cả (${cho_xac_minh})</button></span></div>` : "";

    return `<section class="channel-card knh-kenh">
      <div class="channel-card__head">${srcBadge(channel)}<div><h3>${esc((p && p.ten) || CHANNEL_LABEL[channel])}</h3><p>${esc(tomTat)}</p></div>
        <span class="channel-card__count" title="Số tài khoản">${items.length}</span></div>
      ${viecChung}
      <div class="channel-card__body${items.length > SO_HIEN_SAN ? " is-thu-gon" : ""}"
           data-body="${channel}">${items.map(knDongTaiKhoan).join("")}</div>
      ${items.length > SO_HIEN_SAN ? `<button type="button" class="channel-card__them" data-mo="${channel}"
        data-them="Xem thêm ${items.length - SO_HIEN_SAN} tài khoản" data-bot="Thu gọn">
        Xem thêm ${items.length - SO_HIEN_SAN} tài khoản</button>` : ""}
      <div class="knh-kenh__chan">${knKhaNang(p)}${knNangCaoKenh(channel, items, p)}</div>
    </section>`;
  }).join("") + knKenhChuaNoi(chuaNoi);

  /* KHÔNG dựng lại khi không có gì đổi. Vòng làm mới gọi hàm này 6 giây một
   * lần; dựng lại vô cớ là đóng ô chọn hồ sơ đang thả xuống và cướp tiêu
   * điểm bàn phím của người đang thao tác. Listener gắn bên dưới vẫn còn
   * trên đúng các phần tử cũ, nên dừng ở đây là an toàn. */
  const luoi = $("#connectiongrid");
  if (luoi._knHtml === html) return;
  luoi._knHtml = html;
  luoi.innerHTML = html || '<p class="empty">Chưa nối kênh nào — bắt đầu ở mục Nối kênh mới.</p>';

  $$('[data-verify]').forEach((button) => button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const result = await api(`/channel-accounts/${button.dataset.verify}/verify`, { method: "POST" });
      toast(result.ok ? "Kết nối tốt — nền tảng đã xác nhận tài khoản."
        : `Chưa xác minh được: ${lyDoKetNoi(result)}`, !result.ok);
      await loadSucKhoeKenh();
      loadKetNoi();
    } catch (e) { toast(e.message, true); }
    finally { button.disabled = false; }
  }));
  $$('[data-health]').forEach((b) => b.addEventListener("click", () => kenhSucKhoe(b)));

  /* Tạm ngắt HỎI TRƯỚC và nói hậu quả: bản cũ bấm là ngắt ngay, đứng sát
     nút "Kiểm tra" — một cú bấm trượt là khách nhắn vào hư không. */
  $$('[data-disable]').forEach((button) => button.addEventListener("click", async () => {
    const ten = button.dataset.tenTk || "tài khoản này";
    const ok = await hoiHop({
      tieu_de: `Tạm ngắt “${ten}”?`,
      phu: "Tài khoản ngừng nhận và gửi tin cho tới khi bật lại — tin khách gửi trong lúc ngắt KHÔNG vào hệ thống. Lịch sử hội thoại và thông tin đăng nhập vẫn giữ nguyên.",
      nut: "Tạm ngắt", nguy_hiem: true,
    });
    if (!ok) return;
    try { await api(`/channel-accounts/${button.dataset.disable}/disable`, { method: "POST" }); toast("Đã tạm ngắt tài khoản."); loadKetNoi(); }
    catch (e) { toast(e.message, true); }
  }));

  $$('[data-hsagan]').forEach((o) => o.addEventListener("change", async () => {
    try {
      const d = await api(`/channel-accounts/${o.dataset.hsagan}/ho-so-agent`, {
        method: "PUT",
        body: JSON.stringify({ ho_so_id: o.value || null }),
      });
      toast(d.ho_so_id
        ? `“${d.display_name}” dùng hồ sơ ${o.options[o.selectedIndex].text}.`
        : `“${d.display_name}” quay về cấu hình mặc định.`);
    } catch (e) { toast(e.message, true); loadKetNoi(); }
  }));

  $$('[data-agentbat]').forEach((button) => button.addEventListener("click", async () => {
    const bat = button.dataset.bat === "1";       // đang tắt -> bấm là bật
    /* Hỏi LÝ DO khi tắt, không hỏi khi bật: lý do đi vào cột, nhật ký và
     * hiện ngay trên dòng tài khoản — người hỏi "vì sao kênh này AI không
     * trả lời" vài tuần sau có câu trả lời. */
    let ly_do = "";
    if (!bat) {
      const d = await hoiHop({
        tieu_de: "Tắt AI cho tài khoản này",
        phu: "Tin khách vẫn vào và vẫn chuyển cho người — hệ thống tự tạo một công việc cho mỗi hội thoại.",
        truong: [{
          name: "ly_do", label: "Lý do", hint: "hiện trên dòng tài khoản và trong nhật ký",
          placeholder: "Ví dụ: Trang không phải shop mỹ phẩm", maxlength: 300
        }],
        nut: "Tắt AI", nguy_hiem: true,
      });
      if (!d) return;
      ly_do = d.ly_do || "";
    }
    try {
      const d = await api(`/channel-accounts/${button.dataset.agentbat}/agent`, {
        method: "POST", body: JSON.stringify({ bat, ly_do }),
      });
      toast(d.agent_bat
        ? `AI đã bật lại cho “${d.display_name}”.`
        : `AI đã tắt cho “${d.display_name}”. Tin khách vẫn vào và chuyển cho người.`);
      loadKetNoi();
    } catch (e) { toast(e.message, true); }
  }));

  /* XOÁ TÀI KHOẢN KÊNH.
   *
   * Hỏi máy chủ TRƯỚC xem có xoá được không, rồi mới hiện hộp thoại. Bấm
   * Xoá rồi mới nhận lỗi "còn 12 hội thoại" là bắt người dùng thử để biết
   * — trong khi máy chủ biết câu trả lời từ trước.
   *
   * Lịch sử khách KHÔNG bao giờ bị xoá theo: lược đồ khai `ON DELETE
   * RESTRICT` cho hội thoại, danh tính khách, tin chờ gửi và webhook. */
  $$("[data-xoa-tk]").forEach((button) => button.addEventListener("click", async () => {
    const id = button.dataset.xoaTk;
    const ten = button.dataset.tenTk || "tài khoản này";
    let truoc;
    try {
      truoc = await api("/channel-accounts/" + id + "/co-xoa-duoc");
    } catch (e) { toast(e.message, true); return; }

    if (!truoc.xoa_duoc) {
      await hoiHop({
        tieu_de: `Không xoá được “${ten}”`,
        phu: `Còn ${truoc.dang_giu.join(", ")}. Lịch sử khách không bị xoá theo tài khoản — đó là bằng chứng của cửa hàng. Dùng “Tạm ngắt” để ngừng kênh mà vẫn giữ dữ liệu.`,
        nut: "Đã hiểu",
      });
      return;
    }
    const ok = await hoiHop({
      tieu_de: `Xoá vĩnh viễn “${ten}”?`,
      phu: "Thông tin đăng nhập đã lưu bị xoá theo và KHÔNG khôi phục được; muốn dùng lại phải nối lại từ đầu. Tài khoản này chưa có hội thoại nào nên không mất lịch sử. Chỉ muốn dừng tạm thời thì dùng “Tạm ngắt”.",
      nut: "Xoá vĩnh viễn", nguy_hiem: true,
    });
    if (!ok) return;

    try {
      await api("/channel-accounts/" + id, { method: "DELETE" });
      toast("Đã xoá \"" + ten + "\"");
      loadKetNoi();
    } catch (e) { toast(e.message, true); }
  }));
  /* Mở rộng và THU GỌN LẠI — cùng một nút.
   *
   * Bản trước nút tự xoá sau khi mở, nên muốn thu lại phải tải cả trang. Mở
   * ra mà không đóng lại được thì lần sau người ta ngại bấm.
   *
   * Bật/tắt class thay vì đặt chiều cao: để CSS quyết định cách hiện, JS chỉ
   * nói trạng thái. */
  $$("[data-mo]").forEach((button) => button.addEventListener("click", () => {
    const than = document.querySelector(`[data-body="${button.dataset.mo}"]`);
    if (!than) return;
    const dang_thu_gon = than.classList.toggle("is-thu-gon");
    button.textContent = dang_thu_gon ? button.dataset.them : button.dataset.bot;
    // Thu lại thì kéo mắt về đầu kênh, nếu không người dùng đang đứng giữa
    // danh sách sẽ thấy màn hình nhảy mà không hiểu vì sao.
    if (dang_thu_gon) than.scrollIntoView({ block: "nearest" });
  }));

  /* Quét lại QR khi phiên ĐANG chạy là đăng nhập lại từ đầu: hỏi trước, nói
     rõ trong lúc chờ quét tin có thể gián đoạn. Phiên đã hỏng thì quét ngay. */
  $$('[data-qr]').forEach((button) => button.addEventListener("click", async () => {
    if (button.dataset.dangChay === "1" && !(await hoiHop({
      tieu_de: "Quét lại mã QR?",
      phu: "Tài khoản đang hoạt động. Quét lại sẽ đăng nhập lại phiên Zalo; trong lúc chờ quét, tin có thể gián đoạn vài phút.",
      nut: "Quét lại",
    }))) return;
    quetQR(button.dataset.qr);
  }));

  /*
   * Đăng ký webhook cho TẤT CẢ Trang còn chờ, một lần bấm.
   *
   * 26 Trang bấm tay từng cái là việc không ai làm hết được — và bỏ dở giữa
   * chừng thì những Trang chưa bấm im lặng không nhận tin nào.
   *
   * Chạy TUẦN TỰ chứ không bắn song song: Graph giới hạn tần suất, và 26 lời
   * gọi cùng lúc là cách chắc chắn nhất để bị chặn rồi phải làm lại từ đầu.
   */
  $$("[data-subwebhook-all]").forEach((button) => button.addEventListener("click", async () => {
    const kenh = button.dataset.subwebhookAll;
    const cho = (await api("/channel-accounts"))
      .filter((a) => a.channel === kenh && a.status === "pending");
    if (!cho.length) { toast("Không còn Trang nào chờ."); return; }

    button.disabled = true;
    const chu_cu = button.textContent;
    const hong = [];
    let xong = 0;

    for (const [i, tk] of cho.entries()) {
      button.textContent = `Đang đăng ký ${i + 1}/${cho.length}...`;
      try {
        await api(`/channel-accounts/${tk.id}/dang-ky-webhook`, { method: "POST" });
        xong += 1;
      } catch (e) {
        hong.push(`${tk.display_name}: ${e.message}`);
      }
    }

    button.disabled = false;
    button.textContent = chu_cu;

    /* NÓI RA phần hỏng, không gộp vào một chữ "xong": báo "đã đăng ký 26
     * Trang" trong khi 4 Trang lỗi là xanh giả. */
    if (hong.length) {
      toast(`${xong} Trang đã đăng ký. ${hong.length} Trang HỎNG — xem mục Nhật ký.`, true);
      // Danh sách đầy đủ ra console: toast không đủ chỗ cho 4 dòng lý do.
      console.warn("Trang đăng ký webhook thất bại:", hong);
    } else {
      toast(`${xong} Trang đã đăng ký webhook — tin khách sẽ về từ giờ.`);
    }
    loadKetNoi();
  }));

  /* Đăng ký MỘT Trang vào webhook — bước quyết định có NHẬN được tin hay
   * không. Có token là gửi được ngay nên Trang trông như đã xong; nhận tin
   * thì cần đăng ký riêng, và không gì trên màn hình nói ra điều đó. */
  $$("[data-subwebhook]").forEach((button) => button.addEventListener("click", async () => {
    button.disabled = true;
    const chu = button.textContent;
    button.textContent = "Đang đăng ký...";
    try {
      const r = await api(`/channel-accounts/${button.dataset.subwebhook}/dang-ky-webhook`,
        { method: "POST" });
      toast(`${r.trang} đã đăng ký webhook — tin khách sẽ về từ giờ.`);
    } catch (e) {
      toast(e.message, true);
    } finally {
      button.disabled = false;
      button.textContent = chu;
    }
  }));

  /*
   * Xem verify token để dán sang Meta.
   *
   * KHÔNG hiện sẵn: màn hình Kết nối là chỗ người ta hay chụp lại để hỏi
   * nhau, và một chuỗi bí mật nằm sẵn ở đó sẽ đi theo mọi ảnh chụp. Bấm mới
   * hiện, ngay tại chỗ. Chỉ verify token được ra khỏi vault — access token
   * và app secret thì không (agent/api/channel_accounts.py).
   */
  $$("[data-verifytoken], [data-verifytoken-kenh]").forEach((button) => button.addEventListener("click", async () => {
    // Verify token dùng CHUNG cho mọi Trang của cùng một app — nên nút ở mức
    // kênh chỉ cần hỏi một tài khoản bất kỳ trong kênh đó.
    const id = button.dataset.verifytoken || button.dataset.verifytokenKenh;
    /* Ô của nút mức KÊNH tìm theo thẻ chứa nút: từng mang `data-tokenslot`
       TRÙNG id với ô Sức khoẻ của Trang đầu tiên, hai thứ ghi đè nhau. */
    const cho = button.dataset.verifytokenKenh
      ? button.closest(".channel-card")?.querySelector("[data-tokenslot-kenh]")
      : document.querySelector(`[data-tokenslot="${id}"]`);
    button.disabled = true;
    try {
      const r = await api(`/channel-accounts/${id}/verify-token`);
      const kenh = cho && cho.dataset.tokenslotKenh;
      if (kenh) {
        // Nhớ qua vòng làm mới — nhưng chỉ một phút: chuỗi bí mật không được
        // nằm sẵn trên màn hình mãi.
        state.tokenHien = state.tokenHien || {};
        state.tokenHien[kenh] = { token: r.verify_token, het: Date.now() + 60000 };
        cho.innerHTML = oTokenDaHien(kenh);
      } else if (cho) {
        cho.innerHTML = htmlToken(r.verify_token);
      }
    } catch (e) {
      toast(e.message, true);
    } finally {
      button.disabled = false;
    }
  }));
}

/* Hành động UỶ QUYỀN lên lưới: nút chính theo sức khoẻ, mở dòng thời gian,
 * lịch sử webhook, tuỳ chọn Trang, nối nhanh kênh chưa có tài khoản. Gắn MỘT
 * lần ở cấp tệp — lưới dựng lại innerHTML, gắn lên từng nút là gắn lại mãi. */
$("#connectiongrid")?.addEventListener("click", async (e) => {
  const lam = e.target.closest("[data-kn-lam]");
  if (lam) { await knLam(lam); return; }
  const dtg = e.target.closest("[data-kn-dtg]");
  if (dtg) { knMoDongThoiGian(dtg.dataset.knDtg); return; }
  const nhanh = e.target.closest("[data-kn-noi-nhanh]");
  if (nhanh) { $(`[data-noi="${nhanh.dataset.knNoiNhanh}"]`)?.click(); return; }
  const ls = e.target.closest("[data-kntt-lstk]");
  if (ls) {
    ls.disabled = true;
    try {
      const html = knttBangWebhook(await api(`/ket-noi/webhook?account_id=${encodeURIComponent(ls.dataset.knttLstk)}`));
      state.knLsWh = state.knLsWh || {};
      state.knLsWh[ls.dataset.knttLstk] = html;
      const o = ls.closest(".knh-nangcao")?.querySelector(".kntt-lstk");
      if (o) o.innerHTML = html;
    } catch (err) { toast(err.message, true); }
    finally { ls.disabled = false; }
  }
});

$("#connectiongrid")?.addEventListener("change", async (e) => {
  const s = e.target.closest("[data-kntt-fb]");
  if (!s) return;
  try {
    await api(`/ket-noi/kenh/${s.dataset.knttFb}/tuy-chon`, {
      method: "PUT", body: JSON.stringify({ an_binh_luan_co_sdt: s.value }),
    });
    toast("Đã lưu tuỳ chọn ẩn bình luận cho Trang này");
    const tk = (state.knttTk || {})[s.dataset.knttFb];
    if (tk && tk.an_binh_luan_co_sdt) tk.an_binh_luan_co_sdt.rieng = s.value === "chung" ? null : s.value;
  } catch (err) { toast(err.message, true); }
});
/* ==================== Phân tích 4 tab (BA-PT-01) ====================
 *
 * Định nghĩa từng chỉ số ở agent/api/phan_tich.py.
 * Bốn nhóm báo cáo dùng chung khoảng thời gian (giờ Việt Nam), Popover Bộ lọc
 * và ba cơ chế vẽ biểu đồ SVG tại chỗ (_ptVeDuong, _ptVeCot, _ptVeDonut). */

const UU_TIEN_NHAN = { low: "thấp", normal: "thường", high: "cao", urgent: "gấp" };
const VAI_NHAN = { customer: "Khách hàng", agent: "AI Agent", staff: "Nhân viên", system: "Hệ thống" };
const PT_LOC_TRUONG = [
  ["kenh", "Nền tảng"],
  ["account_id", "Tài khoản kênh"],
  ["nhan_vien", "Nhân viên"],
  ["ho_so", "Hồ sơ AI"],
];

const ptState = { tab: "khach", moLoc: false, duLieu: null, reqSeq: 0 };

function _ptTenKenh(k) {
  if (!k || String(k).trim().toLowerCase() === "khong_ro") return "Chưa xác định";
  if (typeof tenKenhTiepNhan === "function") return tenKenhTiepNhan(k);
  const s = String(k).toLowerCase();
  return (typeof CHANNEL_LABEL !== "undefined" && CHANNEL_LABEL[s])
    || NEN_TANG_LABEL[s] || KENH_TEN[k] || k;
}

function _ptTiLe(x) {
  if (x == null || x === "") return "—";
  const n = Number(x);
  return Number.isFinite(n) ? `${Math.round(n * 100)}%` : "—";
}
function _ptNgayNgan(iso) { return iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : ""; }
function _ptNgayDayDu(iso) { return iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : ""; }

function _ptKpi(nhan, giaTri, phu, tyLe, mau, meo = "") {
  const html = cell(nhan, giaTri, phu, tyLe, mau);
  if (!meo) return html;
  const tip = `<span class="sla-tip-boc"><button type="button" class="sla-goi-y" data-sla-tip `
    + `aria-expanded="false" aria-label="Giải thích ${esc(nhan)}">?</button>`
    + `<span class="sla-tip" role="tooltip"><span class="sla-tip__y">${esc(meo)}</span></span></span>`;
  return html.replace(
    `<span class="readout__label">${esc(nhan)}</span>`,
    `<span class="readout__label"><span>${esc(nhan)}</span>${tip}</span>`,
  );
}

function _ptQuery(f) {
  const q = new URLSearchParams({ tu: f.tu.value, den: f.den.value });
  for (const [k] of PT_LOC_TRUONG) {
    if (f[k] && f[k].value) q.set(k, f[k].value);
  }
  return q.toString();
}

function _ptDongMoLoc(mo) {
  ptState.moLoc = Boolean(mo);
  const pop = $("#ptLocPop"), nut = $("#ptBtnLoc");
  if (pop) pop.hidden = !ptState.moLoc;
  if (nut) {
    nut.setAttribute("aria-expanded", ptState.moLoc ? "true" : "false");
    nut.classList.toggle("is-on", ptState.moLoc || _ptDemLoc($("#ptForm")) > 0);
  }
}

function _ptDemLoc(f) {
  if (!f) return 0;
  return PT_LOC_TRUONG.filter(([k]) => f[k] && f[k].value).length;
}

function _ptCapNhatChipLoc(f) {
  if (!f) return;
  const ds = PT_LOC_TRUONG.filter(([k]) => f[k] && f[k].value).map(([k, nhan]) => {
    const sel = f[k];
    const opt = sel.options[sel.selectedIndex];
    return { k, chu: `${nhan}: ${opt ? opt.textContent : sel.value}` };
  });
  const dem = $("#ptLocDem"), nut = $("#ptBtnLoc"), khung = $("#ptChips");
  if (dem) { dem.hidden = ds.length === 0; dem.textContent = String(ds.length); }
  if (nut) nut.classList.toggle("is-on", ptState.moLoc || ds.length > 0);
  if (khung) {
    khung.hidden = ds.length === 0;
    khung.innerHTML = ds.length
      ? ds.map((c) => `<span class="nhan-loc__chip"><span>${esc(c.chu)}</span>
          <button type="button" class="btn btn--sm btn--ghost nhan-loc__bo" data-pt-bo-chip="${esc(c.k)}"
            aria-label="Bỏ lọc ${esc(c.chu)}">✕</button></span>`).join("")
      + '<button type="button" class="btn btn--sm btn--ghost" data-pt-xoa-het>Xóa lọc</button>'
      : "";
  }
}

async function _ptBoLoc(f) {
  if (state.ptBoLoc) return;
  const b = await api("/phan-tich/bo-loc");
  const tat = '<option value="">Tất cả</option>';
  ganLuaChon(f.kenh, tat + b.kenh.map((k) =>
    `<option value="${esc(k)}">${esc(_ptTenKenh(k))}</option>`).join(""));
  ganLuaChon(f.account_id, tat + b.tai_khoan.map((t) =>
    `<option value="${esc(t.id)}">${esc(t.ten)} (${esc(_ptTenKenh(t.kenh))})</option>`).join(""));
  ganLuaChon(f.nhan_vien, tat + b.nhan_vien.map((n) =>
    `<option value="${esc(n.id)}">${esc(n.ten)}${n.khoa ? " (đã khóa)" : ""}</option>`).join(""));
  ganLuaChon(f.ho_so, tat + b.ho_so.map((h) =>
    `<option value="${esc(h.id)}">${esc(h.ten)}${h.bat === false ? " (đang tắt)" : ""}</option>`).join(""));
  state.ptBoLoc = true;
}

function _ptChonTab(ma) {
  ptState.tab = ma;
  $$("[data-pt-tab]").forEach((b) => {
    const on = b.dataset.ptTab === ma;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
  $$("[data-pt-panel]").forEach((p) => {
    p.hidden = p.dataset.ptPanel !== ma;
  });
  _ptVeBieuDoDangMo();
}

function _ptVeBieuDoDangMo() {
  const p = $(`[data-pt-panel="${ptState.tab}"]`);
  if (!p || p.hidden) return;
  $$(".pt-xu-huong", p).forEach((o) => {
    if (typeof o._veLai === "function") o._veLai();
  });
}

function _ptHienTrangThai(loai, thongDiep = "") {
  const tt = $("#ptTrangThai"), nd = $("#ptNoiDung");
  if (!tt || !nd) return;
  if (loai === "dang_tai") {
    if (!ptState.duLieu) {
      tt.hidden = false;
      tt.innerHTML = '<p class="empty">Đang tải dữ liệu phân tích…</p>';
      nd.hidden = true;
    } else {
      tt.hidden = true;
      nd.hidden = false;
      nd.classList.add("is-loading");
    }
    return;
  }
  nd.classList.remove("is-loading");
  if (loai === "loi") {
    tt.hidden = false;
    tt.innerHTML = `<div class="nk-error"><p class="empty">${esc(thongDiep || "Không tải được dữ liệu báo cáo.")}</p>
      <button type="button" class="btn btn--sm" data-pt-thu-lai>Thử lại</button></div>`;
    nd.hidden = true;
    return;
  }
  tt.hidden = true;
  nd.hidden = false;
}

/* ---------------- Cơ chế biểu đồ SVG dùng chung ---------------- */

function _ptRongKhung(o) {
  const kc = getComputedStyle(o);
  const rong = o.clientWidth - parseFloat(kc.paddingLeft || 0) - parseFloat(kc.paddingRight || 0);
  return Math.max(260, Math.round(rong || 520));
}

function _ptTranDep(v, soNguyen = true) {
  if (soNguyen && v <= 4) return 4;
  if (!(v > 0)) return 1;
  const mu = Math.pow(10, Math.floor(Math.log10(v)));
  const chuan = v / mu;
  const bac = chuan <= 1.5 ? 1.5 : chuan <= 2 ? 2 : chuan <= 3 ? 3 : chuan <= 5 ? 5 : chuan <= 8 ? 8 : 10;
  return Number((bac * mu).toPrecision(10));
}

function _ptGanMeoSvg(o, xFn, n, noiDungFn) {
  const svg = $(".pt-xh", o), doc = $(".pt-xh__doc", o), meo = $(".pt-xh__meo", o);
  if (!svg || !meo) return;
  const W = Number(svg.getAttribute("width")) || 520;
  const L = Number(svg.dataset.left || 42), R = Number(svg.dataset.right || 16);
  svg.addEventListener("pointermove", (ev) => {
    const rect = svg.getBoundingClientRect();
    const i = n <= 1 ? 0 : Math.max(0, Math.min(n - 1,
      Math.round(((ev.clientX - rect.left - L) * (n - 1)) / Math.max(1, W - L - R))));
    const html = noiDungFn(i);
    if (!html) { meo.hidden = true; if (doc) doc.setAttribute("visibility", "hidden"); return; }
    const xi = xFn(i, W);
    if (doc) { doc.setAttribute("x1", xi); doc.setAttribute("x2", xi); doc.setAttribute("visibility", "visible"); }
    meo.innerHTML = html;
    meo.hidden = false;
    const sangTrai = xi > W / 2;
    meo.style.left = sangTrai ? "" : `${Math.min(W - 80, xi + 10)}px`;
    meo.style.right = sangTrai ? `${Math.max(4, W - xi + 10)}px` : "";
  });
  svg.addEventListener("pointerleave", () => {
    meo.hidden = true;
    if (doc) doc.setAttribute("visibility", "hidden");
  });
}

function _ptVeDuong(o, ngay, cfg) {
  if (!o) return;
  o._veLai = () => _ptVeDuong(o, ngay, cfg);
  if (!ngay || !ngay.length || ngay.every((r) => cfg.chuoi.every((c) => !(Number(r[c.k]) > 0)))) {
    o.innerHTML = `<p class="empty">${esc(cfg.trong || "Chưa có dữ liệu phát sinh trong khoảng thời gian này.")}</p>`;
    return;
  }
  const W = _ptRongKhung(o), H = 210, L = 44, R = 16, T = 14, B = 26;
  const n = ngay.length;
  const maxRaw = Math.max(1, ...ngay.flatMap((r) => cfg.chuoi.map((c) => Number(r[c.k] || 0))));
  const dinh = _ptTranDep(maxRaw);
  const x = (i) => (n === 1 ? (L + W - R) / 2 : L + (i * (W - L - R)) / (n - 1));
  const y = (v) => T + (1 - v / dinh) * (H - T - B);
  const fmtY = cfg.dinhDangY || ((v) => num(Math.round(v)));
  const luoi = [0, dinh / 2, dinh].map((v) => `<line class="pt-xh__luoi" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>
    <text class="pt-xh__truc" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${esc(fmtY(v))}</text>`).join("");
  const buoc = Math.max(1, Math.ceil(n / Math.max(1, Math.floor((W - L - R) / 58))));
  const nhanX = ngay.map((r, i) => i === n - 1 || (i % buoc === 0 && n - 1 - i >= buoc)
    ? `<text class="pt-xh__truc" x="${x(i)}" y="${H - 8}" text-anchor="${n > 1 && i === n - 1 ? "end" : n > 1 && i === 0 ? "start" : "middle"}">${esc(_ptNgayNgan(r.ngay))}</text>` : "").join("");
  const duong = cfg.chuoi.map((c, ci) => {
    let d = "", dangVe = false;
    const dau = [];
    ngay.forEach((r, i) => {
      const v = r[c.k];
      if (v == null) { dangVe = false; return; }
      const px = x(i), py = y(Number(v));
      d += `${dangVe ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`;
      dangVe = true;
      dau.push(ci === 0
        ? `<circle class="pt-xh__dau ${c.lop}" cx="${px}" cy="${py}" r="3.8"/>`
        : `<rect class="pt-xh__dau ${c.lop}" x="${px - 3.3}" y="${py - 3.3}" width="6.6" height="6.6" rx="1"/>`);
    });
    return `<path class="pt-xh__duong ${c.lop}" d="${d}"/>${dau.join("")}`;
  }).join("");
  const chuThich = cfg.chuoi.map((c, ci) => `<span class="pt-xh__ct"><svg width="22" height="10" aria-hidden="true">
      <line class="pt-xh__duong ${c.lop}" x1="0" x2="22" y1="5" y2="5"/>${ci === 0
      ? `<circle class="pt-xh__dau ${c.lop}" cx="11" cy="5" r="3.5"/>`
      : `<rect class="pt-xh__dau ${c.lop}" x="8" y="2" width="6" height="6" rx="1"/>`}</svg>${esc(c.ten)}</span>`).join("");
  o.innerHTML = `<div class="pt-xh__chu-thich">${chuThich}</div>
    <div class="pt-xh__khung">
      <svg class="pt-xh" width="${W}" height="${H}" data-left="${L}" data-right="${R}" role="img" aria-label="${esc(cfg.nhanAria || "Biểu đồ xu hướng")}">
        ${luoi}${nhanX}<line class="pt-xh__doc" x1="0" x2="0" y1="${T}" y2="${H - B}" visibility="hidden"/>${duong}
      </svg>
      <div class="pt-xh__meo" hidden></div>
    </div>`;
  _ptGanMeoSvg(o, (i) => x(i), n, (i) => cfg.meo(ngay[i]));
}

function _ptVeCot(o, muc, cfg) {
  if (!o) return;
  o._veLai = () => _ptVeCot(o, muc, cfg);
  if (!muc || !muc.length || cfg.kiemRong(muc)) {
    o.innerHTML = `<p class="empty">${esc(cfg.trong || "Chưa có dữ liệu trong khoảng thời gian này.")}</p>`;
    return;
  }
  const W = _ptRongKhung(o), H = 210, L = cfg.left || 48, R = 14, T = 18, B = 28;
  const n = muc.length, soChuoi = cfg.chuoi.length;
  const dinh = cfg.laPhanTram
    ? 1
    : _ptTranDep(Math.max(1e-6, ...muc.flatMap((m) => cfg.chuoi.map((c) => Number(m[c.k] || 0)))), cfg.soNguyen !== false);
  const y = (v) => T + (1 - Math.max(0, Math.min(dinh, v)) / dinh) * (H - T - B);
  const oRong = (W - L - R) / n;
  const tamX = (i) => L + oRong * (i + 0.5);
  const fmtY = cfg.dinhDangY || (cfg.laPhanTram ? (v) => `${Math.round(v * 100)}%` : (v) => num(Math.round(v)));
  const cacMoc = cfg.laPhanTram ? [0, 0.5, 1] : [0, dinh / 2, dinh];
  const luoi = cacMoc.map((v) => `<line class="pt-xh__luoi" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>
    <text class="pt-xh__truc" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${esc(fmtY(v))}</text>`).join("");
  const buoc = Math.max(1, Math.ceil(n / Math.max(1, Math.floor((W - L - R) / 62))));
  const nhanX = muc.map((m, i) => (n <= 6 || i === n - 1 || (i % buoc === 0 && n - 1 - i >= buoc))
    ? `<text class="pt-xh__truc" x="${tamX(i)}" y="${H - 8}" text-anchor="middle">${esc(cfg.nhanX(m))}</text>` : "").join("");
  const nhomRong = Math.min(soChuoi === 1 ? 42 : 56, oRong * 0.72);
  const cotRong = Math.max(4, (nhomRong - (soChuoi - 1) * 3) / soChuoi);
  const cot = muc.map((m, i) => {
    const x0 = tamX(i) - nhomRong / 2;
    return cfg.chuoi.map((c, ci) => {
      const v = m[c.k];
      const cx = x0 + ci * (cotRong + 3);
      if (v == null) {
        return cfg.hienGiaTri
          ? `<text class="pt-xh__truc" x="${cx + cotRong / 2}" y="${H - B - 6}" text-anchor="middle">—</text>` : "";
      }
      const py = y(Number(v));
      const chieuCao = Math.max(Number(v) > 0 ? 2 : 0, H - B - py);
      return `<rect class="pt-cot ${c.lop}" x="${cx.toFixed(1)}" y="${(H - B - chieuCao).toFixed(1)}" width="${cotRong.toFixed(1)}" height="${chieuCao.toFixed(1)}" rx="3"/>`
        + (cfg.hienGiaTri ? `<text class="pt-xh__truc" x="${cx + cotRong / 2}" y="${Math.max(11, H - B - chieuCao - 5)}" text-anchor="middle">${esc(cfg.hienGiaTri(Number(v)))}</text>` : "");
    }).join("");
  }).join("");
  const chuThich = cfg.chuoi.map((c) => `<span class="pt-xh__ct"><span class="pt-donut__mau ${c.lop}" style="background:${c.mau || "var(--pt-xh-1)"}"></span>${esc(c.ten)}</span>`).join("");
  o.innerHTML = `<div class="pt-xh__chu-thich">${chuThich}</div>
    <div class="pt-xh__khung">
      <svg class="pt-xh" width="${W}" height="${H}" data-left="${L}" data-right="${R}" role="img" aria-label="${esc(cfg.nhanAria || "Biểu đồ cột")}">
        ${luoi}${nhanX}<line class="pt-xh__doc" x1="0" x2="0" y1="${T}" y2="${H - B}" visibility="hidden"/>${cot}
      </svg>
      <div class="pt-xh__meo" hidden></div>
    </div>`;
  const svg = $(".pt-xh", o), meo = $(".pt-xh__meo", o), doc = $(".pt-xh__doc", o);
  svg.addEventListener("pointermove", (ev) => {
    const rect = svg.getBoundingClientRect();
    const idx = Math.max(0, Math.min(n - 1, Math.floor((ev.clientX - rect.left - L) / Math.max(1, oRong))));
    const xi = tamX(idx);
    doc.setAttribute("x1", xi); doc.setAttribute("x2", xi); doc.setAttribute("visibility", "visible");
    meo.innerHTML = cfg.meo(muc[idx]);
    meo.hidden = false;
    const sangTrai = xi > W / 2;
    meo.style.left = sangTrai ? "" : `${Math.min(W - 80, xi + 10)}px`;
    meo.style.right = sangTrai ? `${Math.max(4, W - xi + 10)}px` : "";
  });
  svg.addEventListener("pointerleave", () => { meo.hidden = true; doc.setAttribute("visibility", "hidden"); });
}

function _ptVeDonut(o, phan, cfg) {
  if (!o) return;
  o._veLai = () => _ptVeDonut(o, phan, cfg);
  const tong = (phan || []).reduce((s, x) => s + Number(x.so || 0), 0);
  if (!tong) {
    o.innerHTML = `<p class="empty">${esc(cfg.trong || "Chưa có dữ liệu trong khoảng thời gian này.")}</p>`;
    return;
  }
  const R = 52, C = 2 * Math.PI * R;
  let daQua = 0;
  const cung = phan.filter((x) => x.so > 0).map((x) => {
    const dai = (x.so / tong) * C;
    const el = `<circle cx="72" cy="72" r="${R}" fill="none" stroke="${x.mau}" stroke-width="18"
      stroke-dasharray="${dai.toFixed(2)} ${(C - dai).toFixed(2)}" stroke-dashoffset="${(-daQua).toFixed(2)}"
      transform="rotate(-90 72 72)"><title>${esc(x.ten)}: ${num(x.so)} (${pct(x.so / tong)})</title></circle>`;
    daQua += dai;
    return el;
  }).join("");
  const ds = phan.map((x) => `<div class="pt-donut__muc">
      <span class="pt-donut__nhan"><span class="pt-donut__mau" style="background:${x.mau}"></span><span>${esc(x.ten)}</span></span>
      <span class="pt-donut__so"><b>${num(x.so)}</b> (${_ptTiLe(x.so / tong)})</span>
    </div>`).join("");
  o.innerHTML = `<div class="pt-donut">
    <svg class="pt-donut__vong" width="144" height="144" viewBox="0 0 144 144" role="img" aria-label="${esc(cfg.nhanAria || "Biểu đồ cơ cấu")}">
      <circle cx="72" cy="72" r="${R}" fill="none" stroke="hsl(var(--muted))" stroke-width="18"/>
      ${cung}
      <text class="pt-donut__tong-so" x="72" y="70" text-anchor="middle">${esc(num(tong))}</text>
      <text class="pt-donut__tong-nhan" x="72" y="87" text-anchor="middle">${esc(cfg.tongNhan || "tổng")}</text>
    </svg>
    <div class="pt-donut__ds">${ds}</div>
  </div>`;
}

/* Giữ tên hàm cho biểu đồ xu hướng vận hành theo ngày (kiểm thử hồi quy). */
function _ptVeXuHuong(ngay) {
  _ptVeDuong($("#ptChartVhXuHuong"), ngay, {
    nhanAria: "Xu hướng hội thoại hoạt động và giải quyết theo ngày",
    trong: "Chưa có hội thoại hoạt động hoặc giải quyết trong khoảng này.",
    chuoi: [
      { k: "hoat_dong", ten: "Hội thoại có hoạt động", lop: "pt-xh--dau" },
      { k: "hoi_thoai_giai_quyet", ten: "Hội thoại giải quyết", lop: "pt-xh--xong" },
    ],
    meo: (r) => `<b>${esc(_ptNgayDayDu(r.ngay))}</b>`
      + `<span>Có hoạt động: ${num(r.hoat_dong)} hội thoại (${num(r.moi)} tạo mới)</span>`
      + `<span>Giải quyết: ${num(r.hoi_thoai_giai_quyet)} hội thoại (${num(r.giai_quyet)} lượt)</span>`,
  });
}

/* ---------------- Nạp & vẽ dữ liệu 4 tab ---------------- */

async function loadPhanTich() {
  const f = $("#ptForm");
  if (!f) return;
  if (!f.tu.value) _ptDatKhoang(f, "6");
  const seq = ++ptState.reqSeq;
  _ptCapNhatChipLoc(f);
  const qs = _ptQuery(f);
  const nutExcel = $("#ptExcel");
  if (nutExcel) nutExcel.href = `/api/bao-cao/nhan-vien.xlsx?${qs}`;
  _ptHienTrangThai("dang_tai");

  let d;
  try {
    await _ptBoLoc(f);
    _ptCapNhatChipLoc(f);
    d = await api(`/phan-tich?${qs}`);
  } catch (e) {
    if (seq !== ptState.reqSeq) return;
    _ptHienTrangThai("loi", e.message);
    toast(e.message, true);
    return;
  }
  if (seq !== ptState.reqSeq) return;
  state.ptDaTai = true;
  ptState.duLieu = d;
  _ptHienTrangThai("xong");

  _ptVeTabKhach(d);
  _ptVeTabVanHanh(d);
  _ptVeTabBanHang(d, f);
  _ptVeTabAi(d);
  _ptVeBieuDoDangMo();
}

function _ptVeTabKhach(d) {
  const h = d.hoi_thoai, k = d.khach;
  const tongNhan = d.tin_nhan.reduce((s, r) => s + r.nhan, 0);
  const tongGui = d.tin_nhan.reduce((s, r) => s + r.gui, 0);
  const tongLoi = d.tin_nhan.reduce((s, r) => s + r.loi, 0);
  const ngoaiLeKhach = [];
  if (h.hoat_dong_nhom > 0) ngoaiLeKhach.push(`${num(h.hoat_dong_nhom)} nhóm`);
  if (h.hoat_dong_chua_gan_khach > 0) ngoaiLeKhach.push(`${num(h.hoat_dong_chua_gan_khach)} chưa gắn hồ sơ`);
  const phuKhach = `${num(k.moi)} mới · ${num(k.quay_lai)} quay lại`
    + (ngoaiLeKhach.length ? ` · không tính ${ngoaiLeKhach.join(", ")}` : "");

  $("#ptCskh").innerHTML = [
    _ptKpi("Hội thoại có hoạt động", num(h.hoat_dong), `${num(h.moi)} tạo mới trong kỳ`, null, "plain",
      "Hội thoại có ít nhất một tin nhắn trong kỳ (gồm cả hội thoại nhóm Zalo và hội thoại chưa gắn hồ sơ khách)."),
    _ptKpi("Khách hàng có nhắn", num(k.tong), phuKhach, null, "plain",
      "Hồ sơ khách hàng cá nhân có gửi tin trong kỳ. Không đếm hội thoại nhóm Zalo và hội thoại chưa gắn hồ sơ khách."),
    _ptKpi("Tin nhắn tiếp nhận", num(tongNhan), "chiều khách gửi vào", null, "plain"),
    _ptKpi("Tin nhắn đã gửi", num(tongGui), tongLoi ? `${num(tongLoi)} tin gửi lỗi` : "AI, nhân viên và hệ thống", null, tongLoi ? "halt" : "plain"),
  ].join("");

  $("#ptKhachHienTai").innerHTML = `<span class="pt-tuc-thoi__nhan">Trạng thái hiện tại (tại thời điểm xem)</span>
    <span class="pt-tuc-thoi__muc">Hội thoại đang mở: <b>${num(h.dang_mo)}</b></span>`;

  _ptVeDuong($("#ptChartKhach"), d.theo_ngay, {
    nhanAria: "Xu hướng hội thoại và khách hàng theo ngày",
    trong: "Chưa có hội thoại hoặc khách hàng nhắn tin trong khoảng thời gian này.",
    chuoi: [
      { k: "hoat_dong", ten: "Hội thoại có hoạt động", lop: "pt-xh--dau" },
      { k: "khach", ten: "Khách có nhắn", lop: "pt-xh--xong" },
    ],
    meo: (r) => `<b>${esc(_ptNgayDayDu(r.ngay))}</b>`
      + `<span>Hội thoại hoạt động: ${num(r.hoat_dong)} (${num(r.moi)} tạo mới)</span>`
      + `<span>Khách có nhắn: ${num(r.khach)}</span>`,
  });

  const gomKenh = new Map();
  for (const t of d.tin_nhan) {
    const ma = t.kenh || "khong_ro";
    const cur = gomKenh.get(ma) || { kenh: ma, nhan: 0, gui: 0, loi: 0, chua_gui: 0 };
    cur.nhan += t.nhan; cur.gui += t.gui; cur.loi += t.loi; cur.chua_gui += t.chua_gui;
    gomKenh.set(ma, cur);
  }
  const dsTinKenh = [...gomKenh.values()];
  _ptVeCot($("#ptChartTin"), dsTinKenh, {
    nhanAria: "Lưu lượng tin nhắn gửi và nhận theo nền tảng",
    trong: "Chưa có lưu lượng tin nhắn trong khoảng thời gian này.",
    kiemRong: (ds) => ds.every((x) => !x.nhan && !x.gui),
    chuoi: [
      { k: "nhan", ten: "Tin nhận", lop: "pt-cot--1", mau: "var(--pt-xh-1)" },
      { k: "gui", ten: "Đã gửi", lop: "pt-cot--2", mau: "var(--pt-xh-2)" },
    ],
    nhanX: (x) => _ptTenKenh(x.kenh),
    meo: (x) => `<b>${esc(_ptTenKenh(x.kenh))}</b>`
      + `<span>Tin nhận: ${num(x.nhan)} · Đã gửi: ${num(x.gui)}</span>`
      + (x.loi || x.chua_gui ? `<span>Gửi lỗi: ${num(x.loi)} · Chờ/nháp: ${num(x.chua_gui)}</span>` : ""),
  });

  const tkRows = d.theo_kenh || [];
  $("#ptTheoKenh").innerHTML = `<thead><tr>
    <th>Nền tảng</th><th>Tài khoản kênh</th><th>Hội thoại hoạt động</th>
    <th>Hội thoại mới</th><th>Khách có nhắn</th><th>Tin nhận</th><th>Đã gửi</th><th>Gửi lỗi</th>
    </tr></thead><tbody>${tkRows.length
      ? tkRows.map((r) => `<tr>
        <td>${esc(_ptTenKenh(r.kenh))}</td>
        <td style="text-align:left">${esc(r.tai_khoan)}</td>
        <td>${num(r.hoi_thoai_hoat_dong)}</td>
        <td>${num(r.hoi_thoai_moi)}</td>
        <td>${num(r.khach)}</td>
        <td>${num(r.tin_nhan)}</td>
        <td>${num(r.tin_gui)}</td>
        <td class="${r.tin_loi ? "so--xau" : ""}">${num(r.tin_loi)}</td></tr>`).join("")
      : '<tr><td colspan="8" class="empty">Không có dữ liệu kênh trong khoảng thời gian này.</td></tr>'}</tbody>`;

  $("#ptTin").innerHTML = `<thead><tr><th>Nền tảng</th><th>Vai trò</th><th>Tin nhận</th>
    <th>Đã gửi</th><th>Gửi lỗi</th><th>Chưa gửi / Nháp</th></tr></thead><tbody>${d.tin_nhan.length
      ? d.tin_nhan.map((t) => `<tr><td>${esc(_ptTenKenh(t.kenh))}</td>
        <td style="text-align:left">${esc(VAI_NHAN[t.vai] || t.vai)}</td><td>${num(t.nhan)}</td><td>${num(t.gui)}</td>
        <td class="${t.loi ? "so--xau" : ""}">${num(t.loi)}</td><td>${num(t.chua_gui)}</td></tr>`).join("")
      : '<tr><td colspan="6" class="empty">Không có tin nhắn nào trong khoảng thời gian này.</td></tr>'}</tbody>`;
}

function _ptVeTabVanHanh(d) {
  const h = d.hoi_thoai, s = d.sla;
  const phDau = s.phan_hoi_dau;
  const mcg = s.chuyen_giao || {
    dung_han: 0, tre_han: 0, ty_le_dung_han: null, canh_bao: 0,
    qua_han: 0, dang_cho: 0, khong_han: 0, thoi_gian: { so: 0 }, nhan_vien: []
  };
  const tongViPham = s.vi_pham_tat_ca ?? s.vi_pham;
  const tongCanhBao = s.dau_canh_bao + s.xong_canh_bao + mcg.canh_bao;

  const gqPhu = `${num(h.hoi_thoai_giai_quyet_hoat_dong)}/${num(h.hoat_dong)} hội thoại hoạt động`;
  const gqMeo = `Tỷ lệ hội thoại có hoạt động và được giải quyết trong kỳ. Tổng hội thoại giải quyết (kể cả hội thoại cũ tự đóng): ${num(h.hoi_thoai_giai_quyet)} hội thoại (${num(h.giai_quyet)} lượt).`;

  $("#ptVhKpi").innerHTML = [
    _ptKpi("Tỷ lệ xử lý", _ptTiLe(h.ty_le_xu_ly), gqPhu, h.ty_le_xu_ly, "auto", gqMeo),
    _ptKpi("Phản hồi đầu (trung vị)", _giay(phDau.tat_ca.trung_vi_giay),
      `${num(phDau.tat_ca.so)} lượt · đúng hạn ${_ptTiLe(s.ty_le_dung_han_dau)}`, null, "plain"),
    _ptKpi("Thời gian giải quyết (trung vị)", _giay(s.thoi_gian_giai_quyet.trung_vi_giay),
      `${num(s.thoi_gian_giai_quyet.so)} lượt · đúng hạn ${_ptTiLe(s.ty_le_dung_han_xong)}`, null, "plain"),
    _ptKpi("Hội thoại mở lại", num(h.hoi_thoai_mo_lai ?? h.mo_lai),
      `${num(h.mo_lai)} lượt · dữ liệu từ 20/11/2026`, null, "plain"),
    _ptKpi("Tổng vi phạm SLA trong kỳ", num(tongViPham),
      `${num(tongCanhBao)} cảnh báo sớm`, null, tongViPham ? "halt" : "plain"),
  ].join("");

  $("#ptVhHienTai").innerHTML = `<span class="pt-tuc-thoi__nhan">Trạng thái hiện tại (tại thời điểm xem)</span>
    <span class="pt-tuc-thoi__muc">Đang quá hạn SLA: <b class="${s.qua_han || mcg.qua_han ? "so--xau" : ""}">${num(s.qua_han)}</b> hội thoại (${num(s.qua_han_dau)} chưa phản hồi đầu · ${num(s.qua_han_xong)} chưa giải quyết)</span>
    <span class="pt-tuc-thoi__muc">Chờ nhân viên sau chuyển giao: <b class="${mcg.qua_han ? "so--xau" : ""}">${num(mcg.dang_cho)}</b> lượt (${num(mcg.qua_han)} quá hạn)</span>`;

  const cdm = d.che_do_muc_tieu || {};
  const cd = (m) => (cdm[m] === "gio_lam_viec" ? "giờ làm việc" : "24/7");
  $("#ptSlaNote").textContent = "chỉ tính mục tiêu có hạn";
  const slaTip = $("#ptSlaTip");
  if (slaTip) {
    slaTip.textContent = `Chỉ tính các lượt có đặt thời hạn SLA. Chế độ đo hiện tại: phản hồi đầu (${cd("phan_hoi_dau")}), sau chuyển giao (${cd("phan_hoi_sau_chuyen_giao")}), giải quyết (${cd("giai_quyet")}).`;
  }

  _ptVeXuHuong(d.theo_ngay);

  const dsMucTieuSla = [
    { ten: "Phản hồi đầu", ty_le: s.ty_le_dung_han_dau, dat: s.dau_dat, tre: s.dau_tre },
    { ten: "Sau chuyển giao", ty_le: mcg.ty_le_dung_han, dat: mcg.dung_han, tre: mcg.tre_han },
    { ten: "Giải quyết", ty_le: s.ty_le_dung_han_xong, dat: s.xong_dat, tre: s.xong_tre },
  ];
  _ptVeCot($("#ptSlaXuHuong"), dsMucTieuSla, {
    nhanAria: "Mức độ đáp ứng SLA theo từng mục tiêu",
    trong: "Chưa có mục tiêu SLA nào đến hạn hoặc hoàn tất trong khoảng thời gian này.",
    laPhanTram: true,
    hienGiaTri: (v) => _ptTiLe(v),
    kiemRong: (ds) => ds.every((x) => x.ty_le == null),
    chuoi: [{ k: "ty_le", ten: "Tỷ lệ đúng hạn", lop: "pt-cot--ok", mau: "var(--pt-xh-3)" }],
    nhanX: (x) => x.ten,
    meo: (x) => `<b>${esc(x.ten)}</b>`
      + `<span>${x.ty_le == null ? "Chưa phát sinh mục tiêu có hạn" : `Đúng hạn: ${_ptTiLe(x.ty_le)} (${num(x.dat)} đạt · ${num(x.tre)} trễ)`}</span>`,
  });

  $("#ptNhanVien").innerHTML = `<thead><tr>
    <th>Nhân viên</th><th>HT được giao</th><th>Tin đã gửi</th>
    <th>Phản hồi đầu (trung vị)</th><th>Phản hồi đầu (p90)</th><th>Chưa phản hồi</th>
    <th>Đơn từ HT được giao</th><th>Trễ SLA</th></tr></thead><tbody>${d.nhan_vien.length
      ? d.nhan_vien.map((n) => `<tr>
        <td>${esc(n.ho_ten)}</td><td>${num(n.hoi_thoai)}</td><td>${num(n.tin_gui)}</td>
        <td>${_giay(n.phan_hoi_trung_vi_giay)}</td><td>${_giay(n.phan_hoi_p90_giay)}</td>
        <td class="${n.chua_phan_hoi ? "so--xau" : ""}">${num(n.chua_phan_hoi)}</td>
        <td>${num(n.don)}</td><td class="${n.tre_sla ? "so--xau" : ""}">${num(n.tre_sla)}</td></tr>`).join("")
      : '<tr><td colspan="8" class="empty">Không có nhân viên nào trong phạm vi bộ lọc.</td></tr>'}</tbody>`;

  const dongTg = (ten, r, them = "") => `<tr><td>${esc(ten)}</td><td>${num(r.so)}</td><td>${_giay(r.tb_giay)}</td>
    <td>${_giay(r.trung_vi_giay)}</td><td>${r.ty_le_dung_han !== undefined ? _ptTiLe(r.ty_le_dung_han) : "—"}</td>
    <td style="text-align:left">${esc(them)}</td></tr>`;
  const cg = s.phan_hoi_sau_chuyen_giao;
  const tgVai = s.thoi_gian_giai_quyet.theo_vai || {};
  $("#ptThoiGian").innerHTML = `<thead><tr><th>Thước đo</th><th>Số lượt</th><th>Trung bình</th>
    <th>Trung vị</th><th>Đúng hạn</th><th style="text-align:left">Ghi chú</th></tr></thead><tbody>
    ${dongTg("Phản hồi đầu — AI Agent", phDau.theo_vai.agent, `${phDau.theo_vai.agent.tre_han} trễ`)}
    ${phDau.ho_so.map((r) => dongTg("   AI · " + r.ten, r, `${r.tre_han} trễ`)).join("")}
    ${dongTg("Phản hồi đầu — Nhân viên", phDau.theo_vai.staff, `${phDau.theo_vai.staff.tre_han} trễ`)}
    ${phDau.nhan_vien.map((r) => dongTg("   " + r.ten, r, `${r.tre_han} trễ`)).join("")}
    ${phDau.theo_vai.khong_ro.so ? dongTg("Phản hồi đầu — Chưa ghi vai trò (trước 20/11/2026)", phDau.theo_vai.khong_ro) : ""}
    ${dongTg("Phản hồi sau chuyển giao", cg, cg.chua_phan_hoi ? `${cg.chua_phan_hoi} chưa ai nhắn` : "")}
    ${cg.nhan_vien.map((r) => dongTg("   " + r.ten, r)).join("")}
    ${dongTg("Mục tiêu SLA sau chuyển giao (theo lượt)", { ...mcg.thoi_gian, ty_le_dung_han: mcg.ty_le_dung_han },
    `${mcg.tre_han} trễ · ${mcg.khong_han} không đặt hạn`)}
    ${mcg.nhan_vien.map((r) => dongTg("   " + r.ten, r, `${r.tre_han} trễ`)).join("")}
    ${dongTg("Thời gian giải quyết", { ...s.thoi_gian_giai_quyet, ty_le_dung_han: s.ty_le_dung_han_xong }, `${s.xong_tre} trễ`)}
    ${tgVai.agent ? dongTg("   AI tự giải quyết", tgVai.agent, `${tgVai.agent.tre_han} trễ`) : ""}
    ${tgVai.staff ? dongTg("   Có nhân viên tham gia", tgVai.staff, `${tgVai.staff.tre_han} trễ`) : ""}
    </tbody>`;

  $("#ptNgay").innerHTML = `<thead><tr><th>Ngày</th><th>Hội thoại hoạt động</th><th>Tạo mới</th>
    <th>Hội thoại giải quyết</th><th>Đúng hạn phản hồi đầu</th><th>Đúng hạn giải quyết</th>
    <th>Vi phạm SLA</th><th>Chi phí AI</th></tr></thead><tbody>${d.theo_ngay.map((r) => `<tr><td>${esc(_ptNgayDayDu(r.ngay))}</td><td>${num(r.hoat_dong)}</td><td>${num(r.moi)}</td>
      <td>${num(r.hoi_thoai_giai_quyet)} (${num(r.giai_quyet)} lượt)</td>
      <td>${_ptTiLe(r.ty_le_dung_han_dau)}</td><td>${_ptTiLe(r.ty_le_dung_han_xong)}</td>
      <td class="${r.vi_pham ? "so--xau" : ""}">${num(r.vi_pham)}</td><td>${usd(r.chi_phi_ai_usd)}</td></tr>`).join("")}</tbody>`;
}

function _ptVeTabBanHang(d, f) {
  const ghiChuEl = $("#ptBhGhiChu");
  if (!d.ban_hang || typeof d.ban_hang !== "object") {
    const tb = "Máy chủ chưa cung cấp dữ liệu bán hàng cho phản hồi này.";
    if (ghiChuEl) {
      ghiChuEl.hidden = false;
      ghiChuEl.innerHTML = `<span class="pt-tuc-thoi__nhan">Chưa có dữ liệu bán hàng</span>
        <span>${esc(tb)} Số liệu hiển thị “—”, không giả định bằng 0.</span>`;
    }
    $("#ptBhKpi").innerHTML = [
      _ptKpi("Đơn hàng phát sinh", "—", "dữ liệu chưa được cung cấp", null, "plain"),
      _ptKpi("Đơn giao thành công", "—", "dữ liệu chưa được cung cấp", null, "plain"),
      _ptKpi("Tổng giá trị đơn không hủy", "—", "dữ liệu chưa được cung cấp", null, "plain"),
      _ptKpi("Số tiền đã thu ghi nhận", "—", "dữ liệu chưa được cung cấp", null, "plain"),
      _ptKpi("Tỷ lệ chuyển đổi hội thoại", "—", "dữ liệu chưa được cung cấp", null, "plain"),
    ].join("");
    _ptVeDuong($("#ptChartDonXuHuong"), [], { trong: tb, chuoi: [] });
    _ptVeDonut($("#ptChartDonTrangThai"), [], { trong: tb });
    $("#ptBhSanPham").innerHTML = `<thead><tr>
      <th>Sản phẩm</th><th style="text-align:left">Mã SKU</th><th>Số đơn có đặt</th>
      <th>Tổng số lượng đặt</th><th>Giá trị đặt hàng</th></tr></thead><tbody>
      <tr><td colspan="5" class="empty">${esc(tb)}</td></tr></tbody>`;
    $("#ptBhKenh").innerHTML = `<thead><tr>
      <th>Nền tảng</th><th style="text-align:left">Tài khoản kênh</th><th>Đơn phát sinh</th>
      <th>Giao thành công (hiện tại)</th><th>Đã hủy (hiện tại)</th><th>Tổng giá trị đơn không hủy</th>
      </tr></thead><tbody><tr><td colspan="6" class="empty">${esc(tb)}</td></tr></tbody>`;
    return;
  }

  const bh = d.ban_hang;
  const hoatDong = d.hoi_thoai.hoat_dong;
  const tyLeCd = bh.ty_le_chuyen_doi !== undefined
    ? bh.ty_le_chuyen_doi
    : (hoatDong > 0 && bh.hoi_thoai_co_don != null ? bh.hoi_thoai_co_don / hoatDong : null);
  const coLocHoiThoai = Boolean(f && (f.account_id.value || f.nhan_vien.value || f.ho_so.value));
  if (ghiChuEl) {
    if (coLocHoiThoai && bh.don_ngoai_hoi_thoai_bi_loc > 0) {
      ghiChuEl.hidden = false;
      ghiChuEl.innerHTML = `<span class="pt-tuc-thoi__nhan">Lưu ý phạm vi lọc</span>
        <span>Đang lọc theo thuộc tính hội thoại; có <b>${num(bh.don_ngoai_hoi_thoai_bi_loc)}</b> đơn tạo ngoài hội thoại trong kỳ không được gán vào kết quả này.</span>`;
    } else {
      ghiChuEl.hidden = true;
      ghiChuEl.innerHTML = "";
    }
  }

  $("#ptBhKpi").innerHTML = [
    _ptKpi("Đơn hàng phát sinh", num(bh.tong_don), `${num(bh.khong_huy)} đơn không hủy tạo trong kỳ`, null, "plain"),
    _ptKpi("Đơn giao thành công", num(bh.da_giao),
      `trạng thái hiện tại · ${num(bh.da_huy)} đã hủy`, null, "plain",
      "Phân loại theo trạng thái hiện tại của tập đơn hàng được tạo trong kỳ báo cáo."),
    _ptKpi("Tổng giá trị đơn không hủy", vnd0(bh.gia_tri_khong_huy),
      "đơn tạo trong kỳ (chưa trừ hoàn/phí)", null, "plain",
      "Tổng giá trị đặt hàng của các đơn chưa hủy tạo trong kỳ; không đồng nghĩa doanh thu thuần thực tế."),
    _ptKpi("Số tiền đã thu ghi nhận", vnd0(bh.so_tien_da_thu_ghi_nhan),
      `${num(bh.so_don_ghi_nhan_thu)} đơn · ghi nhận gần nhất trên đơn`, null, "plain",
      "Tổng số tiền đã thu đang ghi nhận gần nhất trên các đơn không hủy có mốc thu tiền trong kỳ; không phải sổ giao dịch thu tiền từng lần."),
    _ptKpi("Tỷ lệ chuyển đổi hội thoại", _ptTiLe(tyLeCd),
      `${num(bh.hoi_thoai_co_don)}/${num(hoatDong)} hội thoại hoạt động có đơn`, tyLeCd, "auto"),
  ].join("");

  _ptVeDuong($("#ptChartDonXuHuong"), bh.theo_ngay, {
    nhanAria: "Xu hướng đơn hàng phát sinh theo ngày",
    trong: "Chưa có đơn hàng nào được tạo trong khoảng thời gian này.",
    chuoi: [
      { k: "tong_don", ten: "Đơn phát sinh", lop: "pt-xh--dau" },
      { k: "khong_huy", ten: "Đơn không hủy", lop: "pt-xh--xong" },
    ],
    meo: (r) => `<b>${esc(_ptNgayDayDu(r.ngay))}</b>`
      + `<span>Đơn phát sinh: ${num(r.tong_don)} (${num(r.khong_huy)} không hủy · ${num(r.da_huy)} đã hủy)</span>`
      + `<span>Giá trị đơn không hủy: ${vnd0(r.gia_tri_khong_huy)}</span>`,
  });

  const mauTrangThai = {
    cho_duyet: "var(--pt-xh-4)",
    da_chot: "var(--pt-xh-1)",
    cho_dong_bo: "var(--pt-xh-muted)",
    da_giao: "var(--pt-xh-3)",
    da_huy: "var(--pt-xh-5)",
  };
  const dsTrangThai = (bh.theo_trang_thai || []).map((x) => ({
    ten: ORDER_LABEL[x.trang_thai] || x.trang_thai,
    so: x.so_don,
    mau: mauTrangThai[x.trang_thai] || "var(--pt-xh-1)",
  }));
  _ptVeDonut($("#ptChartDonTrangThai"), dsTrangThai, {
    nhanAria: "Cơ cấu trạng thái hiện tại của các đơn được tạo trong kỳ",
    tongNhan: "đơn trong kỳ",
    trong: "Chưa có đơn hàng phát sinh trong khoảng thời gian này.",
  });

  const sp = bh.san_pham_dat_nhieu || [];
  $("#ptBhSanPham").innerHTML = `<thead><tr>
    <th>Sản phẩm</th><th style="text-align:left">Mã SKU</th><th>Số đơn có đặt</th>
    <th>Tổng số lượng đặt</th><th>Giá trị đặt hàng</th></tr></thead><tbody>${sp.length
      ? sp.map((r) => `<tr>
        <td>${esc(r.ten)}</td>
        <td style="text-align:left" class="mono">${esc(r.ma)}</td>
        <td>${num(r.so_don)}</td>
        <td>${num(r.so_luong)}</td>
        <td>${vnd0(r.gia_tri)}</td></tr>`).join("")
      : '<tr><td colspan="5" class="empty">Chưa có sản phẩm nào trong các đơn không hủy của kỳ này.</td></tr>'}</tbody>`;

  const kenhRows = bh.theo_kenh || [];
  $("#ptBhKenh").innerHTML = `<thead><tr>
    <th>Nền tảng</th><th style="text-align:left">Tài khoản kênh</th><th>Đơn phát sinh</th>
    <th>Giao thành công (hiện tại)</th><th>Đã hủy (hiện tại)</th><th>Tổng giá trị đơn không hủy</th>
    </tr></thead><tbody>${kenhRows.length
      ? kenhRows.map((r) => `<tr>
        <td>${esc(_ptTenKenh(r.kenh))}</td>
        <td style="text-align:left">${esc(r.tai_khoan)}</td>
        <td>${num(r.tong_don)}</td>
        <td>${num(r.da_giao)}</td>
        <td class="${r.da_huy ? "so--xau" : ""}">${num(r.da_huy)}</td>
        <td>${vnd0(r.gia_tri_khong_huy)}</td></tr>`).join("")
      : '<tr><td colspan="6" class="empty">Chưa có đơn hàng theo kênh trong khoảng thời gian này.</td></tr>'}</tbody>`;
}

function _ptVeTabAi(d) {
  const at = d.ai_tong;
  const cp = d.chi_phi_ai || { tong: {}, theo_ngay: [], theo_model: [], hoi_thoai_chi_phi_cao: [] };
  const cpt = cp.tong || {};

  $("#ptAiTong").innerHTML = [
    _ptKpi("Hội thoại AI tham gia", num(at.hoi_thoai),
      `${num(at.tu_giai_quyet)} tự giải quyết · ${num(at.dang_do || 0)} chưa kết cục`, null, "plain"),
    _ptKpi("Hiệu quả tự động hóa", _ptTiLe(at.tu_dong_hoa),
      `${num(at.tu_giai_quyet)}/${num(d.hoi_thoai.hoat_dong)} hội thoại hoạt động`, at.tu_dong_hoa, "auto",
      "Tỷ lệ hội thoại được AI tự giải quyết trọn vẹn (không cần người can thiệp) trên tổng số hội thoại có hoạt động trong kỳ."),
    _ptKpi("Tỷ lệ chuyển giao thực tế", _ptTiLe(at.ty_le_chuyen_giao_thuc_te),
      `${num(at.ai_tu_chuyen || 0)}/${num(at.hoi_thoai)} hội thoại AI chuyển người`, at.ty_le_chuyen_giao_thuc_te, "assist",
      "Đếm theo hội thoại duy nhất có sự kiện AI chủ động chuyển cho nhân viên trong kỳ (nhiều lần chuyển trên cùng hội thoại chỉ tính 1)."),
    _ptKpi("Tỷ lệ cần người can thiệp", _ptTiLe(at.ty_le_can_nguoi ?? at.ty_le_chuyen_giao),
      `${num(at.can_nguoi)}/${num(at.hoi_thoai)} hội thoại AI tham gia`, null, "plain",
      "Bao gồm hội thoại có sự kiện chuyển người, nhân viên tiếp quản, nhắn tin trực tiếp hoặc duyệt bản nháp của AI trong kỳ."),
    _ptKpi("Chi phí AI trong kỳ", usd(cpt.chi_phi_usd ?? at.chi_phi_usd),
      `≈ ${vnd0(cpt.chi_phi_vnd || 0)} · TB ${usd(cpt.trung_binh_moi_tin_usd)}/tin`, null, "spend"),
    _ptKpi("Tỷ lệ đọc bộ nhớ đệm", _ptTiLe(cpt.ty_le_cache),
      `${num(cpt.token_vao || 0)} token mới · ${num(cpt.token_ra || 0)} đầu ra`, null, "plain",
      "Tỷ lệ token đọc từ bộ nhớ đệm trên tổng token đầu vào gửi lên mô hình (token mới + token bộ nhớ đệm)."),
  ].join("");

  _ptVeDonut($("#ptChartAiKetQua"), [
    { ten: "AI tự giải quyết", so: at.tu_giai_quyet, mau: "var(--pt-xh-3)" },
    { ten: "Cần người can thiệp", so: at.can_nguoi, mau: "var(--pt-xh-4)" },
    { ten: "Chưa kết cục", so: at.dang_do || 0, mau: "var(--pt-xh-muted)" },
  ], {
    nhanAria: "Kết quả xử lý hội thoại của AI trong kỳ",
    tongNhan: "hội thoại AI",
    trong: "Chưa có hội thoại nào có AI tham gia trong khoảng thời gian này.",
  });

  const cpNgay = cp.theo_ngay || [];
  _ptVeCot($("#ptChartAiChiPhi"), cpNgay, {
    nhanAria: "Chi phí AI theo ngày trong kỳ",
    left: 58,
    soNguyen: false,
    trong: cpt.so_tin
      ? `Đã ghi nhận ${num(cpt.so_tin)} tin AI với chi phí $0.0000 trong khoảng này.`
      : "Chưa phát sinh chi phí AI trong khoảng thời gian này.",
    kiemRong: (ds) => ds.every((x) => !(x.chi_phi_usd > 0)),
    dinhDangY: (v) => (v === 0 ? "$0" : "$" + Number(v).toFixed(v >= 0.1 ? 2 : v >= 0.01 ? 3 : 4)),
    chuoi: [{ k: "chi_phi_usd", ten: "Chi phí (USD)", lop: "pt-cot--1", mau: "var(--pt-xh-1)" }],
    nhanX: (x) => _ptNgayNgan(x.ngay),
    meo: (x) => `<b>${esc(_ptNgayDayDu(x.ngay))}</b>`
      + `<span>Chi phí: ${usd(x.chi_phi_usd)} (≈ ${vnd0(x.chi_phi_vnd)}) · ${num(x.so_tin)} tin</span>`
      + `<span>Token: ${num(x.token_vao)} mới · ${num(x.token_cache)} bộ nhớ đệm · ${num(x.token_ra)} đầu ra</span>`,
  });

  $("#ptAi").innerHTML = `<thead><tr><th>Hồ sơ AI</th><th>Hội thoại</th><th>Tự giải quyết</th>
    <th>Cần người</th><th>Chưa kết cục</th><th>Thành công</th><th>Chuyển giao</th>
    <th>Cần can thiệp</th><th>Có căn cứ</th><th>Không căn cứ</th><th>Chưa đánh giá</th><th>Chi phí</th></tr></thead><tbody>${d.ai.length ? d.ai.map((a) => `<tr><td>${esc(a.ten)}</td><td>${num(a.hoi_thoai)}</td>
      <td>${num(a.tu_giai_quyet)}</td><td>${num(a.can_nguoi)}</td><td>${num(a.dang_do)}</td>
      <td>${_ptTiLe(a.ty_le_thanh_cong)}</td><td>${_ptTiLe(a.ty_le_chuyen_giao_thuc_te)}</td>
      <td>${_ptTiLe(a.ty_le_can_nguoi)}</td><td>${_ptTiLe(a.ty_le_co_can_cu)}</td>
      <td class="${a.ty_le_khong_can_cu ? "so--xau" : ""}">${_ptTiLe(a.ty_le_khong_can_cu)}</td>
      <td>${_ptTiLe(a.ty_le_chua_danh_gia)}</td>
      <td>${usd(a.chi_phi_usd)}</td></tr>`).join("")
      : '<tr><td colspan="12" class="empty">Không có tin AI nào trong khoảng thời gian này.</td></tr>'}</tbody>`;

  const dsModel = cp.theo_model || [];
  $("#ptAiModel").innerHTML = `<thead><tr><th>Mô hình</th><th>Số tin</th><th>Độ trễ TB</th>
    <th>Token vào / ra</th><th>Chi phí</th></tr></thead><tbody>${dsModel.length
      ? dsModel.map((m) => `<tr>
        <td class="pt-wrap">${esc(m.model)}</td>
        <td>${num(m.so_tin)}</td>
        <td>${m.tre_tb_ms == null ? "—" : (m.tre_tb_ms / 1000).toFixed(1) + "s"}</td>
        <td>${num(m.token_vao)} / ${num(m.token_ra)}</td>
        <td>${usd(m.chi_phi_usd)}</td></tr>`).join("")
      : '<tr><td colspan="5" class="empty">Chưa có dữ liệu mô hình trong kỳ.</td></tr>'}</tbody>`;

  const dsTop = cp.hoi_thoai_chi_phi_cao || [];
  $("#ptAiTop").innerHTML = `<thead><tr><th>Khách hàng</th><th style="text-align:left">Kênh</th>
    <th>Tin AI</th><th>Chi phí trong kỳ</th></tr></thead><tbody>${dsTop.length
      ? dsTop.map((h) => `<tr>
        <td class="pt-wrap">${esc(h.khach_ten)} <span class="hint mono">#${esc(h.id.slice(0, 8))}</span></td>
        <td style="text-align:left" class="pt-wrap">${esc(_ptTenKenh(h.kenh))} · ${esc(h.tai_khoan)}</td>
        <td>${num(h.so_tin_ai)}</td>
        <td>${usd(h.chi_phi_usd)} <span class="hint">(${vnd0(h.chi_phi_vnd)})</span></td></tr>`).join("")
      : '<tr><td colspan="4" class="empty">Chưa có hội thoại phát sinh chi phí AI trong kỳ.</td></tr>'}</tbody>`;
}

/* ---------------- Sự kiện thanh điều hướng, khoảng nhanh & Popover Bộ lọc ---------------- */

function _ptDatKhoang(f, k) {
  const nay = new Date();
  f.den.value = _ngayVN(nay);
  f.tu.value = k === "thang" ? f.den.value.slice(0, 8) + "01"
    : _ngayVN(new Date(nay.getTime() - Number(k) * 86400000));
  $$("[data-pt-khoang]", f).forEach((b) => b.classList.toggle("is-on", b.dataset.ptKhoang === k));
}

$$("[data-pt-tab]").forEach((b) => {
  b.id = `pt-nut-${b.dataset.ptTab}`;
  document.getElementById(`pt-tab-${b.dataset.ptTab}`)?.setAttribute("aria-labelledby", b.id);
});

$("#ptTabbar")?.addEventListener("click", (ev) => {
  const nut = ev.target.closest("[data-pt-tab]");
  if (nut) _ptChonTab(nut.dataset.ptTab);
});

$("#ptForm")?.addEventListener("submit", (ev) => {
  ev.preventDefault();
  _ptDongMoLoc(false);
  loadPhanTich();
});

$("#ptForm")?.addEventListener("click", (ev) => {
  const khoang = ev.target.closest("[data-pt-khoang]");
  if (khoang) {
    _ptDatKhoang($("#ptForm"), khoang.dataset.ptKhoang);
    loadPhanTich();
    return;
  }
  if (ev.target.closest("#ptBtnLoc")) {
    _ptDongMoLoc(!ptState.moLoc);
    return;
  }
  if (ev.target.closest("#ptXoaLoc")) {
    const f = $("#ptForm");
    for (const [k] of PT_LOC_TRUONG) if (f[k]) f[k].value = "";
    _ptDongMoLoc(false);
    loadPhanTich();
  }
});

$("#ptForm")?.addEventListener("change", (ev) => {
  if (ev.target.type === "date") {
    $$("[data-pt-khoang]", $("#ptForm")).forEach((b) => b.classList.remove("is-on"));
  }
});

$("#ptChips")?.addEventListener("click", (ev) => {
  const f = $("#ptForm");
  if (!f) return;
  const bo = ev.target.closest("[data-pt-bo-chip]");
  if (bo) {
    const k = bo.dataset.ptBoChip;
    if (f[k]) f[k].value = "";
    loadPhanTich();
    return;
  }
  if (ev.target.closest("[data-pt-xoa-het]")) {
    for (const [k] of PT_LOC_TRUONG) if (f[k]) f[k].value = "";
    loadPhanTich();
  }
});

$("#ptTrangThai")?.addEventListener("click", (ev) => {
  if (ev.target.closest("[data-pt-thu-lai]")) loadPhanTich();
});

document.addEventListener("click", (ev) => {
  if (ptState.moLoc && !ev.target.closest(".pt-loc-wrap")) _ptDongMoLoc(false);
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && ptState.moLoc) _ptDongMoLoc(false);
});

if (!window._slaTipDocBound) {
  window._slaTipDocBound = true;
  const dongHetTip = (tru = null) => {
    $$(".sla-tip-boc.is-open").forEach((b) => {
      if (b !== tru) {
        b.classList.remove("is-open");
        const nut = b.querySelector("[data-sla-tip]");
        nut?.setAttribute("aria-expanded", "false");
        if (document.activeElement === nut) nut.blur();
      }
    });
  };
  document.addEventListener("click", (ev) => {
    const nut = ev.target.closest?.("[data-sla-tip]");
    if (nut) {
      ev.preventDefault();
      const boc = nut.closest(".sla-tip-boc");
      const dangMo = boc.classList.contains("is-open");
      dongHetTip(boc);
      boc.classList.toggle("is-open", !dangMo);
      nut.setAttribute("aria-expanded", dangMo ? "false" : "true");
      if (dangMo) nut.blur();
      return;
    }
    if (!ev.target.closest?.(".sla-tip-boc")) dongHetTip();
  });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") dongHetTip(); });
}

let _ptXhCho = null;
window.addEventListener("resize", () => {
  clearTimeout(_ptXhCho);
  _ptXhCho = setTimeout(() => {
    if (state.view === "sohieu") _ptVeBieuDoDangMo();
  }, 180);
});

/* ---------------- Đổi ưu tiên hội thoại ---------------- */
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-doi-uu-tien]");
  if (!b) return;
  const cid = b.dataset.doiUuTien;
  const d = await hoiHop({
    tieu_de: "Đổi mức ưu tiên",
    phu: "Nâng ưu tiên rút hạn SLA đang chạy (tính từ bây giờ, không trễ hơn hạn cũ). "
      + "Hạ ưu tiên KHÔNG kéo dài hạn của lượt này — mức mới áp dụng khi hội thoại mở lại.",
    truong: [
      {
        name: "uu_tien", label: "Mức mới", type: "select", value: b.dataset.uuTien,
        options: Object.entries(UU_TIEN_NHAN).map(([value, label]) => ({ value, label }))
      },
      {
        name: "ly_do", label: "Lý do", type: "textarea", required: true, maxlength: 500,
        placeholder: "vd khách khiếu nại, khách sỉ cần gấp…"
      },
    ],
    nut: "Đổi",
  });
  if (!d) return;
  try {
    const r = await api(`/conversations/${cid}/uu-tien`, {
      method: "PUT",
      body: JSON.stringify({
        uu_tien: d.uu_tien, ly_do: d.ly_do,
        version: b.dataset.version ? Number(b.dataset.version) : null
      }),
    });
    const rut = r.han_dau_moi !== r.han_dau_cu || r.han_xong_moi !== r.han_xong_cu;
    toast(`Đã đổi sang mức ${UU_TIEN_NHAN[r.uu_tien]}.${rut ? " Hạn SLA đã được rút ngắn." : " Hạn SLA của lượt này giữ nguyên."}`);
    if (state.openConv === cid) await loadThread(cid);
  } catch (e) { toast(e.message, true); }
});
/* ---------------- chuông thông báo nội bộ ----------------
 *
 * Chuông nằm ở thanh trên, KHÔNG có mục riêng trên thanh điều hướng: thông
 * báo là lối tắt tới hội thoại / việc / đơn, không phải một màn để làm việc.
 * Bấm một dòng = đánh dấu đã đọc + đi tới chỗ liên quan. Đọc KHÔNG làm xong
 * việc gì: duyệt nháp, nhận hội thoại, đóng việc vẫn làm ở màn của chúng.
 *
 * Số chưa đọc làm mới theo vòng 6 giây và theo luồng SSE (10-vong-lam-moi).
 * Hỏng thì KHÔNG toast — vòng 6 giây sẽ bắn toast mãi — mà giữ số cũ và ghi
 * console; danh sách mở ra thì báo lỗi ngay trong khung. */

/* `loc`: "" (tất cả) | "can_xu_ly" | "chua_doc" — UX-19-04. Lọc ở máy chủ,
   không ở đây: danh sách phân trang 20 dòng, lọc sau khi cắt trang thì tải thêm
   ra trang rỗng dù trang sau còn việc cần xử lý. */
const chuong = { mo: false, loc: "", ds: [], conNua: false, dangTai: false,
                 dangTaiThem: false, reqSeq: 0, loiThem: "",
                 soChuaDoc: 0, soCanXuLy: 0 };

function veSoChuong(n) {
  const o = $("#chuongSo");
  if (!o) return;
  o.textContent = n > 99 ? "99+" : String(n || "");
  o.hidden = !n;
  $("#chuongNut")?.setAttribute("aria-label", n ? `Thông báo — ${n} chưa đọc` : "Thông báo");
}

async function taiSoThongBao() {
  if (!$("#chuongNut")) return;
  try {
    const d = await api("/toi/thong-bao/so-chua-doc");
    veSoChuong(d.chua_doc);
  } catch (e) {
    console.warn("Không tải được số thông báo chưa đọc", e);
  }
}

const CHUONG_HUONG_DAN = {
  ai_chuyen_giao: "Bấm để mở hội thoại, tiếp quản và phản hồi khách.",
  duoc_giao_hoi_thoai: "Bấm để mở hội thoại và xử lý.",
  can_duyet: "Bấm để kiểm tra và duyệt trước khi gửi.",
  duoc_giao_viec: "Mở công việc để xem chi tiết và thực hiện.",
  sla_sap_tre: "Ưu tiên mở hội thoại phản hồi trước khi quá hạn.",
  sla_tre: "Đã quá hạn SLA — mở hội thoại xử lý ngay.",
  viec_chua_giao: "Mở công việc để phân công người phụ trách.",
  viec_huy: "Kiểm tra thông tin công việc đã hủy.",
  viec_qua_han: "Mở công việc quá hạn để xử lý ngay.",
  kenh_can_xac_thuc: "Mở Kết nối kênh để xác thực lại hoặc quét QR kết nối.",
  tin_nhan_that_bai: "Mở hội thoại hoặc Ca trực để kiểm tra và gửi lại tin.",
  duoc_giao_khach: "Mở hồ sơ khách hàng để theo dõi và chăm sóc.",
};

function tbLamSachNoiDung(t) {
  const goc = String((t && t.noi_dung) || "").trim();
  if (!goc) return "";
  if (t.loai !== "ai_chuyen_giao") return goc;
  const low = goc.toLowerCase();
  if (low.includes("tool_calls") || low.includes("tool_use") || low.includes("malformed_function_call")) {
    return "AI gặp lỗi kỹ thuật khi gọi công cụ hỗ trợ — chưa thể tự trả lời khách.";
  }
  if (low.includes("max_tokens") || low.includes("giới hạn độ dài")) {
    return "AI phản hồi bị gián đoạn do vượt giới hạn độ dài — cần nhân viên trả lời tiếp.";
  }
  if (low.includes("model dừng bất thường")) {
    return "AI gặp sự cố kỹ thuật khi xử lý câu trả lời — cần nhân viên tiếp quản.";
  }
  if (low.includes("độ tin cậy thấp") || low.includes("không đủ căn cứ")) {
    return "AI chưa đủ căn cứ rõ ràng từ tài liệu — cần nhân viên kiểm tra và phản hồi khách.";
  }
  return goc.replace(/\s*\((?:tool_calls|tool_use|\d+(?:\.\d+)?)\)\s*/gi, " ").trim();
}

/* Nhóm hiển thị (UX-19-04), do máy chủ tính từ TÌNH TRẠNG THẬT của thứ được
   trỏ tới (`agent/core/thong_bao_noi_bo.py::LOAI_HANH_DONG`): việc đã xong thì
   "Được giao việc" không còn là "cần xử lý". Thiếu trường (bản máy chủ cũ)
   thì coi là cần xử lý — giấu nhầm một việc cần làm tệ hơn hiện thừa. */
const CHUONG_NHOM = {
  can_xu_ly: "Cần xử lý",
  da_xu_ly: "Đã xử lý",
  thong_tin: "Thông tin",
};

/* Mô tả NGẮN: một câu, tối đa ~110 ký tự. Phần dài vẫn còn trong `title`
   để rê chuột đọc; danh sách là để quét, không phải để đọc từng dòng. */
function tbNgan(chu, toiDa = 110) {
  const s = String(chu || "").trim();
  return s.length > toiDa ? s.slice(0, toiDa - 1).trimEnd() + "…" : s;
}

function dongThongBao(t) {
  const ai = [t.ten_khach, t.kenh].filter(Boolean).map(esc).join(" · ");
  const noiDung = tbLamSachNoiDung(t);
  const nhom = t.nhom || (t.can_xu_ly === false ? "da_xu_ly" : "can_xu_ly");
  const khoa = t.mo_duoc === false;
  const ketQua = khoa ? nhom : (t.ket_qua_nghiep_vu || nhom);
  const nhanTrangThai = khoa
    ? (nhom === "thong_tin" ? "Thông tin" : "Ngoài phạm vi")
    : (t.nhan_trang_thai || CHUONG_NHOM[nhom] || "");
  // Hướng dẫn "bấm để làm gì" chỉ có nghĩa khi CÒN việc để làm và còn quyền mở.
  const huongDan = (!khoa && nhom === "can_xu_ly")
    ? (t.huong_dan || CHUONG_HUONG_DAN[t.loai] || "").trim() : "";
  return `<button type="button" class="chuong__dong chuong__dong--${esc(nhom)}${t.da_doc ? "" : " is-moi"}${khoa ? " chuong__dong--khoa" : ""}" role="listitem"
      data-tb="${esc(t.id)}" title="${esc(noiDung)}">
    <span class="chuong__hang">
      <span class="chuong__loai chuong__loai--${esc(t.loai)}">${esc(t.nhan_loai)}</span>
      <span class="chuong__nhom chuong__nhom--${esc(ketQua)}">${esc(nhanTrangThai)}</span>
      <time class="chuong__gio" datetime="${esc(t.tao_luc)}">${esc(clock(t.tao_luc))}${t.da_doc ? "" : " · chưa đọc"}</time>
    </span>
    <b class="chuong__tieude">${esc(t.tieu_de)}</b>
    ${noiDung ? `<span class="chuong__phu chuong__mota">${esc(tbNgan(noiDung))}</span>` : ""}
    ${ai ? `<span class="chuong__phu chuong__ai">${ai}</span>` : ""}
    ${huongDan ? `<span class="chuong__huongdan">${esc(huongDan)}</span>` : ""}
  </button>`;
}

const CHUONG_RONG = {
  "": "Chưa có thông báo nào.",
  can_xu_ly: "Không còn thông báo nào cần xử lý.",
  chua_doc: "Không có thông báo chưa đọc.",
};

function veLocChuong() {
  $$("[data-chuong-loc]").forEach((b) => {
    const bat = b.dataset.chuongLoc === chuong.loc;
    b.classList.toggle("is-on", bat);
    b.setAttribute("aria-pressed", String(bat));
  });
  const so = { can_xu_ly: chuong.soCanXuLy, chua_doc: chuong.soChuaDoc };
  $$("[data-chuong-so]").forEach((o) => {
    const n = so[o.dataset.chuongSo] || 0;
    o.textContent = n > 99 ? "99+" : String(n || "");
    o.hidden = !n;
  });
}

function veLoiThemChuong() {
  const o = $("#chuongLoi");
  if (!o) return;
  o.textContent = chuong.loiThem || "";
  o.hidden = !chuong.loiThem;
}

function veDanhSachChuong() {
  const ds = $("#chuongDs");
  if (!ds) return;
  ds.innerHTML = chuong.ds.length
    ? chuong.ds.map(dongThongBao).join("")
    : `<p class="empty">${CHUONG_RONG[chuong.loc] || CHUONG_RONG[""]}</p>`;
  veLoiThemChuong();
  $("#chuongThem").hidden = !chuong.conNua;
  veLocChuong();
}

/* "Tải thêm thông báo" (BA-TB-02 / UX-19-02): khoá nút + "Đang tải…" trong lúc gọi,
   dùng keyset cursor tránh trùng/sót khi có thông báo mới, rồi cuộn tới dòng mới đầu tiên. */
function nutThemChuong(dangTai) {
  const nut = $("#chuongThem");
  if (!nut) return;
  nut.disabled = dangTai;
  nut.setAttribute("aria-busy", String(dangTai));
  nut.innerHTML = dangTai
    ? '<span class="chuong__xoay" aria-hidden="true"></span>Đang tải…' : "Tải thêm thông báo";
}

async function taiDanhSachChuong(them = false) {
  if (them && (chuong.dangTai || chuong.dangTaiThem || !chuong.conNua || !chuong.ds.length)) return;
  const seq = ++chuong.reqSeq;
  chuong.dangTai = true;
  chuong.dangTaiThem = them;
  const soCu = them ? chuong.ds.length : 0;
  chuong.loiThem = "";
  veLoiThemChuong();
  if (them) {
    nutThemChuong(true);
  } else if (!chuong.ds.length) {
    const ds = $("#chuongDs");
    if (ds) ds.innerHTML = '<p class="empty" role="status">Đang tải thông báo…</p>';
    const nut = $("#chuongThem");
    if (nut) nut.hidden = true;
  }
  try {
    const q = new URLSearchParams({ gioi_han: "20" });
    if (them) {
      const cuoi = chuong.ds[chuong.ds.length - 1];
      if (cuoi && cuoi.tao_luc && cuoi.id) {
        q.set("bo_qua", "0");
        q.set("truoc_luc", String(cuoi.tao_luc));
        q.set("truoc_id", String(cuoi.id));
      } else {
        q.set("bo_qua", String(soCu));
      }
    } else {
      q.set("bo_qua", "0");
    }
    if (chuong.loc === "chua_doc") q.set("chua_doc", "true");
    if (chuong.loc === "can_xu_ly") q.set("can_xu_ly", "true");
    const d = await api(`/toi/thong-bao?${q}`);
    if (seq !== chuong.reqSeq) return;
    const moi = Array.isArray(d.thong_bao) ? d.thong_bao : [];
    if (them) {
      const daCo = new Set(chuong.ds.map((x) => x.id));
      chuong.ds = chuong.ds.concat(moi.filter((x) => x && !daCo.has(x.id)));
    } else {
      chuong.ds = moi;
    }
    chuong.conNua = d.con_nua;
    chuong.soChuaDoc = d.chua_doc || 0;
    chuong.soCanXuLy = d.can_xu_ly || 0;
    veSoChuong(d.chua_doc);
    nutThemChuong(false);
    veDanhSachChuong();
    if (them) {
      const moiDau = $$("#chuongDs [data-tb]")[soCu];
      if (moiDau) {
        moiDau.scrollIntoView({ behavior: "smooth", block: "nearest" });
        moiDau.focus({ preventScroll: true });
      }
    }
  } catch (e) {
    if (seq !== chuong.reqSeq) return;
    nutThemChuong(false);
    /* Hỏng lúc "Tải thêm thông báo" thì GIỮ những dòng đã có — xoá cả danh sách để
       báo một lỗi trang 2 là đổi một sự cố nhỏ lấy một màn trống. */
    if (them) {
      chuong.loiThem = `Không tải thêm được thông báo: ${e.message}`;
      veLoiThemChuong();
      toast(chuong.loiThem, true);
    } else {
      $("#chuongDs").innerHTML = `<p class="empty">Không tải được thông báo: ${esc(e.message)}</p>`;
    }
  } finally {
    if (seq === chuong.reqSeq) {
      chuong.dangTai = false;
      chuong.dangTaiThem = false;
    }
  }
}

function moDongChuong(mo) {
  chuong.mo = mo;
  $("#chuongKhung").hidden = !mo;
  $("#chuongNut").setAttribute("aria-expanded", mo ? "true" : "false");
  if (mo) taiDanhSachChuong(false);
}

/* Đi tới chỗ thông báo trỏ vào. Dùng đúng một đường điều hướng chung cho cả
 * chuông thông báo và Nhật ký hệ thống (BUG-TB-02): mở thẳng side panel đơn
 * hàng, chi tiết hội thoại, chi tiết việc, hồ sơ khách hoặc kết nối kênh. */
async function diToiLienKet(lk, t = null) {
  if (t && t.mo_duoc === false) {
    toast(t.ly_do_khong_mo || "Đối tượng đã bị xóa hoặc bạn không còn quyền truy cập.", true);
    return false;
  }
  if (!lk) return false;
  const chay = async () => {
    if (lk.loai === "hoi_thoai") {
      state.openConv = lk.id;
      state.mobileViewingChat = true;
      state.cuonToiChiTiet = true;
      if (doiMan("hoithoai") === false) return false;
      return true;
    }
    if (lk.loai === "don_hang") {
      if (doiMan("donhang") === false) return false;
      if (typeof dhTaiChiTiet === "function") await dhTaiChiTiet(lk.id, true);
      return true;
    }
    if (lk.loai === "cong_viec") {
      if (typeof window.moCongViec === "function") return await window.moCongViec(lk.id);
      if (doiMan("cv-danh-sach") === false) return false;
      return true;
    }
    if (lk.loai === "khach_hang") {
      if (lk.id && typeof openCustomer === "function") {
        openCustomer(lk.id);
        return state.view === "khachhang";
      }
      return doiMan("khachhang") !== false;
    }
    if (lk.loai === "tai_khoan_kenh") {
      return doiMan("cc-ket-noi") !== false;
    }
    return false;
  };
  return typeof _chayDieuHuongGop === "function" ? await _chayDieuHuongGop(chay) : await chay();
}

$("#chuongNut")?.addEventListener("click", (e) => {
  e.stopPropagation();
  moDongChuong(!chuong.mo);
});

$("#chuongLoc")?.addEventListener("click", (e) => {
  const nut = e.target.closest("[data-chuong-loc]");
  if (!nut || nut.dataset.chuongLoc === chuong.loc) return;
  chuong.loc = nut.dataset.chuongLoc;
  chuong.ds = [];
  chuong.conNua = false;
  chuong.loiThem = "";
  const ds = $("#chuongDs");
  if (ds) ds.scrollTop = 0;
  veLocChuong();
  taiDanhSachChuong(false);
});

$("#chuongThem")?.addEventListener("click", () => taiDanhSachChuong(true));

$("#chuongDocHet")?.addEventListener("click", async () => {
  try {
    await api("/toi/thong-bao/da-doc-het", { method: "POST" });
    await taiDanhSachChuong();
  } catch (e) { toast(e.message, true); }
});

$("#chuongDs")?.addEventListener("click", async (e) => {
  const nut = e.target.closest("[data-tb]");
  if (!nut) return;
  const t = chuong.ds.find((x) => x.id === nut.dataset.tb);
  if (!t) return;
  if (!t.da_doc) {
    try {
      await api(`/toi/thong-bao/${encodeURIComponent(t.id)}/da-doc`, { method: "POST" });
      t.da_doc = true;
      taiSoThongBao();
    } catch (err) { console.warn("Không đánh dấu đã đọc được", err); }
  }
  moDongChuong(false);
  await diToiLienKet(t.lien_ket, t);
});

/* Bấm ra ngoài hoặc Esc thì đóng — khung nổi che mất nội dung bên dưới. */
document.addEventListener("click", (e) => {
  if (chuong.mo && !e.target.closest("#chuong")) moDongChuong(false);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && chuong.mo) { moDongChuong(false); $("#chuongNut")?.focus(); }
});
/* ---------------- Trách nhiệm trong hội thoại ----------------
 *
 * Mọi việc trong một hội thoại phải quy được về người (hoặc AI) đã làm nó
 * (rà soát 20.11.2026). Trước bản này màn hội thoại chỉ hiện "Nhân viên"
 * không tên; không ai duyệt, không hồ sơ agent nào, không lưới nào — dù phần
 * lớn dữ liệu ấy nằm sẵn trong CSDL.
 *
 * QUY ƯỚC HIỂN THỊ (chủ dự án, 21.11.2026):
 *   · Dưới mỗi tin MỘT dòng: Thời gian · Người gửi · Trạng thái.
 *   · Thông tin kỹ thuật (độ tin cậy, nguồn, thời gian xử lý, model, chi
 *     phí) KHÔNG hiện mặc định — chỉ trong "Chi tiết" / "Xem căn cứ".
 *   · Độ tin cậy KHÔNG BAO GIỜ hiện thành phần trăm: "87%" đọc như xác suất
 *     câu trả lời đúng, mà nó chỉ là điểm khớp tài liệu. Người trực thấy
 *     "Có căn cứ" / "Thiếu căn cứ"; con số thô chỉ ở phần kỹ thuật.
 *   · Lịch sử xử lý (bàn giao, sửa, duyệt, từ chối, đề xuất AI) nằm trong
 *     panel "Chi tiết" của hội thoại, không chiếm chỗ thường trực ở đầu
 *     hội thoại.
 *
 * Tệp này giữ phần VẼ; `03-hoi-thoai.js` gọi vào. Tách riêng vì 03 đã gần
 * trần 1000 dòng.
 */

/* Giờ của MỘT tin: hôm nay thì hh:mm, ngày khác thì kèm ngày. Chỉ hh:mm là
 * người đọc lại hội thoại ba ngày tuổi tưởng mọi tin cùng một buổi — và
 * "khách nhắn 9:05, mình trả lời 9:07" thật ra là cách nhau hai ngày. */
function gioTin(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const nay = new Date();
  const cungNgay = d.getFullYear() === nay.getFullYear()
    && d.getMonth() === nay.getMonth() && d.getDate() === nay.getDate();
  const gio = hhmm(iso);
  if (cungNgay) return gio;
  const ngay = d.toLocaleDateString("vi-VN", {
    day: "2-digit", month: "2-digit",
    ...(d.getFullYear() !== nay.getFullYear() ? { year: "numeric" } : {}),
  });
  return `${ngay} ${gio}`;
}

/* Người gửi, cụ thể nhất có thể. Trả "" khi không có gì cụ thể hơn — nhãn
 * chung theo vai nằm ở `const who` trong `03-hoi-thoai.js`, một bảng duy
 * nhất cho cả bốn vai. Nhân viên KHÔNG tên là thông tin vô dụng khi hai
 * người trực cùng ca. Trong nhóm: tên NGƯỜI GỬI tin, không phải tên nhóm. */
function tenTacGia(m, nguoiGuiNhom, tenKhach) {
  const tg = m.tac_gia || {};
  if (nguoiGuiNhom) return nguoiGuiNhom;
  if (m.role === "staff" && tg.ten) return `Nhân viên (${tg.ten})`;
  if (m.role === "customer" && tenKhach) return `Khách hàng (${tenKhach})`;
  return "";
}

/* Trạng thái lấy NGUYÊN từ `delivery_status` (dữ liệu nền tảng trả về) —
 * không suy đoán. Tin khách vào (`received`) không có trạng thái gửi. */
const TRANG_THAI_TIN = {
  sent: "Đã gửi", delivered: "Đã nhận", read: "Đã đọc",
  draft: "Bản nháp", queued: "Đang gửi", sending: "Đang gửi",
  failed: "Gửi lỗi, đang thử lại", dead: "Không gửi được", cancelled: "Đã huỷ",
};

function trangThaiTin(m) {
  if (m.role === "customer" || m.delivery_status === "received") return "";
  return TRANG_THAI_TIN[m.delivery_status] || "";
}

/* Ai đã sửa / duyệt — một dòng chữ nhỏ cạnh dòng meta, không phải chip to:
 * thông tin cần truy được, không cần đập vào mắt mỗi lần đọc hội thoại. */
function ghiChuNguoiXuLy(m) {
  const tg = m.tac_gia || {};
  const phan = [];
  if (tg.sua_boi) phan.push(`đã sửa bởi ${tg.sua_boi}`);
  else if (m.sua_boi) phan.push(`đã sửa bởi ${m.sua_boi}`);
  if (tg.duyet_boi) phan.push(`duyệt bởi ${tg.duyet_boi}`);
  return phan.length ? `<span class="msg__ghi">${esc(phan.join(" · "))}</span>` : "";
}

function nhanCanCu(m) {
  const cc = m.dau_vet_ai && m.dau_vet_ai.can_cu;
  if (cc && cc.nhan) return cc.nhan;
  if (m.grounded === true) return "Có căn cứ";
  if (m.grounded === false) return "Thiếu căn cứ";
  return "";
}

/* Năm trạng thái căn cứ (mục 16) do MÁY CHỦ phân loại từ kết quả tra cứu
 * thật của lượt — `agent/core/dau_vet_ai.py::phan_loai_can_cu`. Không phần
 * trăm. Tin cũ chưa có phân loại thì lui về Có/Thiếu căn cứ như trước. */
const TAG_CAN_CU = {
  du: "auto",
  chua_du: "assist",
  khong_co: "halt",
  mau_thuan: "halt",
  khong_can: "plain",
};

function tagCanCu(m) {
  const cc = m.dau_vet_ai && m.dau_vet_ai.can_cu;
  if (cc && cc.ma) return TAG_CAN_CU[cc.ma] || "plain";
  return m.grounded ? "auto" : "assist";
}

function veCanCuPhanLoai(m) {
  const cc = m.dau_vet_ai && m.dau_vet_ai.can_cu;
  if (!cc || !cc.ma || cc.ma === "du" || cc.ma === "khong_can") return "";
  const ds = (mang) => (mang || []).map((x) => `<li>${esc(x)}</li>`).join("");
  return `<div class="ctt__canh">
    ${cc.huong_dan ? `<p><b>${esc(cc.huong_dan)}</b></p>` : ""}
    ${(cc.mau_thuan || []).length ? `<ul class="ctt__ds">${ds(cc.mau_thuan)}</ul>` : ""}
    ${(cc.thieu || []).length ? `<ul class="ctt__ds">${ds(cc.thieu)}</ul>` : ""}
    ${cc.cau_cho ? `<p class="hint">Câu chờ trung lập (KHÔNG phải câu trả lời nghiệp vụ):</p>
      <blockquote class="ctt__trich">${esc(cc.cau_cho)}</blockquote>
      <button type="button" class="btn btn--sm" data-dung-cau-cho="${esc(cc.cau_cho)}">Dùng câu chờ</button>` : ""}
  </div>`;
}

/* "Dùng câu chờ": chỉ ĐIỀN vào ô soạn, không gửi — người trực vẫn là người bấm Gửi. */
document.addEventListener("click", (e) => {
  const nut = e.target.closest("[data-dung-cau-cho]");
  if (!nut) return;
  const o = $('#replyform [name="text"]');
  if (!o) return;
  // Bấm từ ngăn căn cứ đầy đủ thì đóng ngăn: nó che đúng ô soạn vừa điền.
  if (nut.closest(".ngan-phu")) dongNganPhu();
  o.value = nut.dataset.dungCauCho;
  o.focus();
});

/* "Xem căn cứ" trên BẢN NHÁP AI (chế độ gợi ý) — người duyệt cần nó để quyết
 * gửi hay sửa. Tin khác: "Chi tiết" (cùng bảng, kèm thông tin kỹ thuật). */
function nutChiTietTin(m, draft) {
  const coGi = m.role === "agent" || m.tac_gia?.sua_boi || m.tac_gia?.duyet_boi || m.sua_boi;
  if (!coGi) return "";
  const mo = state.chiTietTin && state.chiTietTin.has(String(m.id));
  const nhan = draft ? "Xem căn cứ" : "Chi tiết";
  const can = draft && nhanCanCu(m)
    ? `<span class="tag tag--${tagCanCu(m)}">${esc(nhanCanCu(m))}</span>` : "";
  return `${can}<button type="button" class="msg__goc-nut" data-chi-tiet-tin="${esc(m.id)}"
    aria-expanded="${mo ? "true" : "false"}">${mo ? "Ẩn" : nhan}</button>`;
}

function dongCT(tieu, chi) {
  return `<div class="ctt__dong"><b>${tieu}</b>${chi ? `<span>${chi}</span>` : ""}</div>`;
}

/* Nguồn tài liệu xếp theo điểm khớp, cao trước (UX-16-02). Dấu vết lưu theo
 * thứ tự các lần tra trong lượt — hai lần tra là hai cụm xen nhau, và tài
 * liệu khớp nhất có thể nằm cuối. Thiếu điểm thì xuống cuối; bằng điểm thì
 * giữ thứ tự gốc (sắp ổn định theo chỉ số). Điểm thô KHÔNG hiện cạnh tên —
 * chỉ trong phần Kỹ thuật (quy ước 21.11.2026). */
function sapXepNguon(ds) {
  const diem = (t) => {
    const d = t && t.diem != null && t.diem !== "" ? Number(t.diem) : NaN;
    return Number.isFinite(d) ? d : -Infinity;
  };
  return (ds || []).map((t, i) => ({ t, i }))
    .sort((a, b) => (diem(b.t) - diem(a.t)) || (a.i - b.i)).map((x) => x.t);
}

/* Đoạn trích: phần đầu hiện ngay, toàn văn gấp lại. Một đoạn 1.500 ký tự
 * bung sẵn là thứ đẩy câu trả lời đang cần duyệt ra khỏi màn hình. */
const TRICH_NGAN = 220;
function veTrich(s) {
  const chu = String(s || "").trim();
  if (!chu) return "";
  if (chu.length <= TRICH_NGAN) return `<blockquote class="ctt__trich">${esc(chu)}</blockquote>`;
  const cat = chu.slice(0, TRICH_NGAN);
  const dau = cat.slice(0, Math.max(cat.lastIndexOf(" "), TRICH_NGAN - 40)).trim();
  return `<blockquote class="ctt__trich">${esc(dau)}…</blockquote>
    <details class="ctt__toan"><summary>Xem toàn văn đoạn trích</summary>
      <blockquote class="ctt__trich">${esc(chu)}</blockquote></details>`;
}

/* Chi tiết NGAY TRONG luồng tin (UX-16-01): bản TÓM — căn cứ, tên vài tài
 * liệu, công cụ nào đã tra, lưới nào đã bắt, ai sửa/duyệt. Bản cũ bung cả
 * trích đoạn và JSON kết quả công cụ vào giữa hội thoại; một bản nháp có ba
 * tài liệu là ba màn hình cuộn chen giữa câu khách hỏi và câu trả lời cần
 * duyệt. Bản đầy đủ mở trong ngăn bên (`veCanCuDayDu`). */
function veChiTietTin(m, draft) {
  if (!(state.chiTietTin && state.chiTietTin.has(String(m.id)))) return "";
  const dv = m.dau_vet_ai || null;
  const tg = m.tac_gia || {};
  const nguoi = [
    tg.sua_boi ? dongCT("Sửa bởi", esc(tg.sua_boi + (tg.sua_luc ? " lúc " + gioTin(tg.sua_luc) : ""))) : "",
    tg.duyet_boi ? dongCT("Duyệt bởi", esc(tg.duyet_boi + (tg.duyet_luc ? " lúc " + gioTin(tg.duyet_luc) : ""))) : "",
  ].join("");
  if (m.role !== "agent") return nguoi ? `<div class="ctt ctt--gon">${nguoi}</div>` : "";
  const ten = dv && (dv.tri_thuc || []).length
    ? sapXepNguon(dv.tri_thuc).map((t) => t.title || "(không tên)") : (m.sources || []);
  const tomTL = ten.length
    ? esc(ten.slice(0, 2).join(" · ")) + (ten.length > 2 ? ` <span class="hint">và ${ten.length - 2} tài liệu khác</span>` : "")
    : "không trích tài liệu nào";
  const cc = dv ? [...new Set((dv.cong_cu || []).map((c) => c.ten))] : [];
  return `<div class="ctt ctt--gon">
    ${dongCT("Căn cứ", esc(nhanCanCu(m) || "—"))}
    ${veCanCuPhanLoai(m)}
    ${dongCT("Tài liệu", tomTL)}
    ${dongCT("Dữ liệu nghiệp vụ", cc.length ? esc(cc.join(" · ")) : "không tra")}
    ${dv && dv.luoi ? dongCT("Lớp lưới đã bắt", esc(dv.luoi.nhan || dv.luoi.ma)) : ""}
    ${dv && dv.chuyen_nguoi && dv.chuyen_nguoi.co ? dongCT("Chuyển người", esc(dv.chuyen_nguoi.ly_do || "")) : ""}
    ${nguoi}
    ${dv ? "" : '<p class="hint">Tin AI này soạn trước khi hệ thống lưu dấu vết — chỉ còn tên tài liệu.</p>'}
    <div class="ctt__nut">
      <button type="button" class="btn btn--sm" data-can-cu-day-du="${esc(m.id)}">Xem đầy đủ căn cứ</button>
      ${dv && dv.luot_id ? `<button type="button" class="btn btn--sm btn--ghost" data-xem-luot="${esc(dv.luot_id)}">Xem chi tiết lượt xử lý</button>` : ""}
    </div>
  </div>`;
}

/* Bảng căn cứ ĐẦY ĐỦ của một tin, trong ngăn bên. Ba phần căn cứ — tài liệu
 * (xếp theo mức khớp, trích đoạn gấp), dữ liệu nghiệp vụ công cụ trả về,
 * quy tắc và lớp lưới đã áp — rồi người xử lý và phần kỹ thuật. KHÔNG có
 * suy luận thô của model: hệ thống không lưu nó, và nó không phải căn cứ.
 * Tham số công cụ đã che số điện thoại/email và ẩn họ tên, địa chỉ ở máy
 * chủ (`agent/core/dau_vet_ai.py`). */
function veCanCuDayDu(m) {
  const dv = m.dau_vet_ai || null;
  const tg = m.tac_gia || {};
  const tl = sapXepNguon(dv ? dv.tri_thuc : []);
  const triThuc = tl.length
    ? tl.map((t, i) => `<li class="nguon">
        <div class="nguon__dau"><span class="nguon__hang" aria-label="Hạng ${i + 1}">${i + 1}</span>
          <b>${esc(t.title || "(không tên)")}</b>${
          t.version != null ? ` <span class="tag tag--plain">phiên bản ${esc(t.version)}</span>` : ""}</div>
        ${veTrich(t.trich)}</li>`).join("")
    : (m.sources || []).map((n) => `<li class="nguon"><b>${esc(n)}</b></li>`).join("");
  const congCu = dv && (dv.cong_cu || []).length
    ? dv.cong_cu.map((c) => `<li><details class="ctt__toan"><summary><b>${esc(c.ten)}</b></summary>
        <pre class="pre">${esc(JSON.stringify(c.ket_qua ?? null, null, 2))}</pre></details></li>`).join("")
      + (dv.cong_cu_bo_bot ? `<li class="hint">… và ${esc(dv.cong_cu_bo_bot)} lần gọi nữa không lưu chi tiết.</li>` : "")
    : "";
  const che = (dv && dv.che_do) || {};
  const quyTac = dv ? [
    dongCT("Hồ sơ agent", esc((dv.ho_so && dv.ho_so.ten) || "Mặc định")),
    dongCT("Chế độ", esc((che.chung === "auto" ? "AI tự gửi" : "AI soạn, người duyệt")
      + (che.duyet_rieng ? " · hội thoại này bắt duyệt trước khi gửi" : ""))),
    dv.luoi ? dongCT("Lớp lưới đã bắt", esc(dv.luoi.nhan || dv.luoi.ma)) : dongCT("Lớp lưới", "không lưới nào bắt"),
    dv.chuyen_nguoi && dv.chuyen_nguoi.co ? dongCT("Chuyển người", esc(dv.chuyen_nguoi.ly_do || "")) : "",
    (dv.goi_ky_nang || []).length ? dongCT("Gói kỹ năng", esc(dv.goi_ky_nang.join(" · "))) : "",
  ].join("") : '<p class="hint">Tin AI này soạn trước khi hệ thống lưu dấu vết — chỉ còn tên tài liệu.</p>';
  const tc = dv && dv.tin_cay;
  const diemTL = tl.filter((t) => t.diem != null)
    .map((t) => `${t.title || "(không tên)"} ${Number(t.diem).toFixed(2)}`).join(" · ");
  const kyThuat = [
    m.confidence != null ? dongCT("Điểm khớp tài liệu", esc(Number(m.confidence).toFixed(2)
      + (tc && tc.nguong != null ? ` (ngưỡng chuyển người ${Number(tc.nguong).toFixed(2)})` : ""))) : "",
    diemTL ? dongCT("Điểm khớp từng tài liệu", esc(diemTL)) : "",
    (dv && dv.model) || m.model ? dongCT("Model", esc((dv && dv.model) || m.model)) : "",
    m.latency_ms ? dongCT("Thời gian xử lý", esc(m.latency_ms + " ms")) : "",
    m.cost_usd != null || m.cost != null ? dongCT("Chi phí", esc(usd(m.cost_usd ?? m.cost))) : "",
  ].join("");
  const nguoi = [
    tg.sua_boi ? dongCT("Sửa bởi", esc(tg.sua_boi + (tg.sua_luc ? " lúc " + gioTin(tg.sua_luc) : ""))) : "",
    tg.duyet_boi ? dongCT("Duyệt bởi", esc(tg.duyet_boi + (tg.duyet_luc ? " lúc " + gioTin(tg.duyet_luc) : ""))) : "",
  ].join("");
  return `<div class="ctt ctt--day">
    ${dongCT("Căn cứ", esc(nhanCanCu(m) || "—"))}
    ${veCanCuPhanLoai(m)}
    <h4 class="ctt__dau">Tài liệu đã dùng <span class="hint">· xếp theo mức khớp, cao trước</span></h4>
    ${triThuc ? `<ol class="nguon-ds">${triThuc}</ol>` : '<p class="hint">Không trích tài liệu nào.</p>'}
    <h4 class="ctt__dau">Dữ liệu nghiệp vụ công cụ trả về</h4>
    ${congCu ? `<ul class="ctt__ds">${congCu}</ul>` : '<p class="hint">Không tra dữ liệu nghiệp vụ nào.</p>'}
    <h4 class="ctt__dau">Quy tắc đã áp</h4>${quyTac}
    ${nguoi ? `<h4 class="ctt__dau">Người xử lý</h4>${nguoi}` : ""}
    ${kyThuat ? `<details class="ctt__kt"><summary>Kỹ thuật</summary>${kyThuat}</details>` : ""}
  </div>`;
}

/* ---------------- Lịch sử xử lý (UX-18-04) ----------------
 * MỘT dòng thời gian trong panel "Chi tiết": bàn giao, sửa và duyệt bản
 * nháp, từ chối bản nháp, đề xuất của AI và quyết định của người. Trước đây
 * bốn thứ ấy nằm bốn nơi — lịch sử bàn giao trong panel, "đã sửa bởi" dưới
 * từng tin, thẻ đề xuất xen trong luồng, việc từ chối chỉ trong Nhật ký —
 * và câu "ai đã làm gì với hội thoại này" phải ghép tay.
 *
 * Hàm THUẦN để test chạy thật bằng node. Mới nhất ở trên, như bản cũ. */
function gopLichSuXuLy({ banGiao = [], tin = [], deXuat = [], suKien = [] } = {}) {
  const ds = [];
  const them = (x) => ds.push({ nguoi: "", chi_tiet: "", ...x });
  for (const b of banGiao) {
    them({ luc: b.luc, loai: b.loai || "ban_giao", tieu_de: b.tieu_de, nguoi: b.nguoi_lam || "",
           chi_tiet: b.chi_tiet || "", ket_thuc: b.ket_thuc || null });
  }
  // Ai từ chối và vì sao chỉ có trong nhật ký (tin chỉ đổi sang "cancelled").
  const tuChoi = new Map(suKien.filter((e) => e.kind === "ai.ban_nhap.tu_choi")
    .map((e) => [String((e.chi_tiet || {}).message_id || ""), e]));
  const ngan = (s) => { const t = String(s || "").trim(); return t.length > 120 ? t.slice(0, 120) + "…" : t; };
  for (const m of tin) {
    if (m.role !== "agent") continue;
    const tg = m.tac_gia || {};
    const sua = tg.sua_boi || m.sua_boi;
    if (sua) {
      them({ luc: tg.sua_luc || m.sua_luc || m.created_at, loai: "sua", tieu_de: "Sửa bản nháp AI",
             nguoi: sua, chi_tiet: ngan(m.content), tin_id: m.id });
    }
    if (tg.duyet_boi) {
      them({ luc: tg.duyet_luc || m.created_at, loai: "duyet",
             tieu_de: sua ? "Duyệt và gửi bản đã sửa" : "Duyệt và gửi bản nháp AI",
             nguoi: tg.duyet_boi, chi_tiet: sua ? "" : ngan(m.content), tin_id: m.id });
    }
    if (m.delivery_status === "cancelled") {
      const e = tuChoi.get(String(m.id));
      const lyDo = e && e.chi_tiet && e.chi_tiet.ly_do;
      // Chỉ nhận tên khi nhật ký xếp tác nhân là NHÂN VIÊN: bộ phân loại
      // của nhật ký xếp mọi kind "ai.*" là AI, kể cả việc người bấm Từ chối
      // — hiện "bởi AI" ở đây là nói sai người đã quyết.
      const tn = e && e.tac_nhan;
      them({ luc: e ? e.luc : m.created_at, loai: "tu_choi", tieu_de: "Từ chối bản nháp AI",
             nguoi: tn && tn.loai === "nhan_vien" ? (tn.ten || "") : "",
             chi_tiet: lyDo ? "Lý do: " + lyDo
               : (e ? ngan(m.content) : "Giờ ghi là lúc AI soạn — nhật ký chưa cho biết ai từ chối."),
             tin_id: m.id });
    }
  }
  for (const d of deXuat) {
    const ten = (d.de_xuat && d.de_xuat.tieu_de) || d.ten_hanh_dong || "hành động";
    them({ luc: d.tao_luc, loai: "de_xuat", tieu_de: `AI đề xuất: ${ten}`, nguoi: "AI",
           chi_tiet: [d.nhan_trang_thai, d.ly_do_can_duyet].filter(Boolean).join(" · ") });
    if (d.duyet_boi) {
      them({ luc: d.duyet_luc || d.tao_luc, loai: "de_xuat_duyet", tieu_de: `Phê duyệt đề xuất: ${ten}`,
             nguoi: d.duyet_boi });
    }
    if (d.tu_choi_boi) {
      them({ luc: d.tu_choi_luc || d.tao_luc, loai: "de_xuat_tu_choi", tieu_de: `Từ chối đề xuất: ${ten}`,
             nguoi: d.tu_choi_boi, chi_tiet: d.ly_do_tu_choi ? "Lý do: " + d.ly_do_tu_choi : "" });
    }
  }
  const ms = (x) => { const t = Date.parse(x.luc || ""); return Number.isNaN(t) ? 0 : t; };
  return ds.map((x, i) => ({ x, i })).sort((a, b) => (ms(b.x) - ms(a.x)) || (b.i - a.i)).map((o) => o.x);
}

function veLichSuXuLyHtml(bo, c) {
  if (!bo || bo.dangTai && !bo.items) return '<p class="hint">Đang tải…</p>';
  if (bo.loi) return `<p class="hint">Không tải được: ${esc(bo.loi)}</p>`;
  const dx = state.deXuatDangMo && state.deXuatDangMo.id === String(c.id) ? state.deXuatDangMo.ds : [];
  const ds = gopLichSuXuLy({ banGiao: bo.items || [], tin: c.messages || [], deXuat: dx, suKien: bo.suKien || [] });
  const canh = bo.loiSuKien ? `<p class="hint">Không đọc được nhật ký từ chối: ${esc(bo.loiSuKien)}</p>` : "";
  return canh + (ds.length ? ds.map((m) => `<div class="lichsu__dong lichsu__dong--${esc(m.loai)}">
      <b>${esc(m.tieu_de)}</b>
      <span class="msg__meta">${esc(gioTin(m.luc))}${m.nguoi ? " · bởi " + esc(m.nguoi) : ""}${
        m.ket_thuc ? " · kết thúc " + esc(gioTin(m.ket_thuc)) : ""}</span>
      ${m.chi_tiet ? `<p>${esc(m.chi_tiet)}</p>` : ""}
    </div>`).join("") : '<p class="hint">Chưa có bàn giao, duyệt hay đề xuất nào.</p>');
}

/* Khoá làm mới của lịch sử: version của hội thoại KHÔNG đổi khi từ chối hay
 * sửa bản nháp — chỉ theo version là dòng thời gian đứng yên sau đúng những
 * việc nó sinh ra để ghi. */
function khoaLichSu(c) {
  const tin = c.messages || [];
  return `${c.version}:${tin.length}:${tin.filter((m) => m.delivery_status === "cancelled").length}`;
}

function capNhatChiTietHoiThoai(drawerEl, c, laCuaToi) {
  if (!drawerEl || !c) return;
  const content = drawerEl.querySelector(".convo-drawer__content");
  if (!content) return;
  content.innerHTML = _noiDungChiTietHT(c, laCuaToi);
}

/* ---------------- Chi tiết hội thoại ----------------
 * Người đang giữ, nhóm, và lịch sử xử lý — trong MỘT panel mở bằng nút
 * "Chi tiết" ở đầu hội thoại. Tải lịch sử khi MỞ, tải lại khi khoá đổi;
 * không gọi mỗi 6 giây cho một panel không ai mở. */
function veChiTietHoiThoai(c, laCuaToi) {
  const id = String(c.id);
  if (state.moChiTietHT !== id) return "";
  const anim = state.vuaMoChiTietHT === id ? " is-animating" : "";
  return `<div class="convo-drawer-backdrop" id="convo-drawer-backdrop"></div>
  <aside class="convo-drawer is-open${anim}" id="convo-drawer" aria-label="Chi tiết hội thoại">
    <div class="convo-drawer__header">
      <div class="convo-drawer__header-left">
        <h3 class="convo-drawer__title">Chi tiết hội thoại</h3>
        <span class="convo-drawer__id">#${esc(c.id)}</span>
      </div>
      <button type="button" class="btn btn--sm btn--ghost convo-drawer__close" id="btn-dong-chitiet-ht"
        aria-label="Đóng chi tiết hội thoại" title="Đóng (Esc)">✕ Đóng</button>
    </div>
    <div class="convo-drawer__content">${_noiDungChiTietHT(c, laCuaToi)}</div>
  </aside>`;
}

/* Thân panel — MỘT hàm cho cả lần vẽ đầu lẫn lần cập nhật khi panel được
 * giữ qua vòng làm mới (bản trước chép hai lần, và hai bản đã bắt đầu lệch). */
function _noiDungChiTietHT(c, laCuaToi) {
  const id = String(c.id);
  const bo = state.lichSuPC && state.lichSuPC[id];
  if (!bo || bo.khoa !== khoaLichSu(c)) taiLichSuPhanCong(c);
  let giu;
  if (c.mode !== "human") giu = c.assigned_to_ten ? `AI đang xử lý · theo dõi: ${esc(c.assigned_to_ten)}` : "AI đang xử lý";
  else if (!c.assigned_to) giu = "Chưa ai nhận";
  else giu = `${esc(laCuaToi ? "Bạn" : (c.assigned_to_ten || "Đồng nghiệp"))}${
    c.assigned_team_ten ? " · nhóm " + esc(c.assigned_team_ten) : ""}`;
  /* Ưu tiên, chế độ AI, Version, trạng thái, kênh — dời từ thanh thông tin
   * xuống đây (mục 6.1, 6.2, 6.7, 6.8): cần khi tra cứu, không cần mỗi lần
   * đọc hội thoại. Hạn phản hồi KHÔNG có ở đây (mục 15.7) — cảnh báo đi qua
   * chuông. "Đổi" ưu tiên đòi `hoi_thoai.nhan` như máy chủ (uu_tien.py). */
  const doiUuTien = state.toiQuyen && state.toiQuyen.has("hoi_thoai.nhan") && c.state !== "resolved"
    ? ` <button type="button" class="btn btn--sm btn--ghost" data-doi-uu-tien="${esc(c.id)}"
        data-uu-tien="${esc(c.priority || "normal")}" data-version="${c.version || ""}">Đổi</button>` : "";
  const cheDo = { auto: "AI tự gửi", assist: "AI soạn, người duyệt", human: "Nhân viên xử lý" }[c.mode] || c.mode || "—";
  const dx = state.deXuatDangMo && state.deXuatDangMo.id === id ? state.deXuatDangMo.ds : [];
  const soMuc = bo && bo.items
    ? gopLichSuXuLy({ banGiao: bo.items, tin: c.messages || [], deXuat: dx, suKien: bo.suKien || [] }).length : 0;
  const moBanGiao = !!(state.moBanGiao && state.moBanGiao[id]);
  return `
      <!-- 1. Thông tin xử lý -->
      <section class="convo-drawer__sec">
        <h4 class="ctt__dau convo-drawer__sec-title">Thông tin xử lý</h4>
        ${dongCT("Người đang giữ", giu)}
        ${dongCT("Trạng thái", esc(c.state === "resolved" ? "Đã giải quyết" : (SIGNAL_LABEL[c.status] || c.status || "—")))}
        ${dongCT("Chế độ AI", esc(cheDo))}
        <div class="ctt__dong"><b>Ưu tiên</b><span>${esc(UU_TIEN_NHAN[c.priority] || c.priority || "thường")}</span>${doiUuTien}</div>
      </section>

      ${typeof veMucDonHangHT === "function" ? veMucDonHangHT(c) : ""}

      <!-- 2. Thông tin hội thoại -->
      <section class="convo-drawer__sec">
        <h4 class="ctt__dau convo-drawer__sec-title">Thông tin hội thoại</h4>
        ${dongCT("Kênh", `${esc(c.account_name || "—")} · ${esc(CHANNEL_LABEL[c.account_channel] || c.account_channel || "")}`)}
        ${dongCT("Thời gian tạo", esc(gioTin(c.created_at) || "—"))}
        ${dongCT("Cập nhật", esc(gioTin(c.updated_at) || "—"))}
        ${dongCT("Version", esc(c.version || 1))}
      </section>

      <!-- 3. Lịch sử xử lý (một dòng thời gian, thu gọn mặc định) -->
      <section class="convo-drawer__sec">
        <details class="convo-drawer__details" id="accordion-ban-giao" data-bg-id="${esc(id)}" ${moBanGiao ? "open" : ""}>
          <summary class="convo-drawer__summary">
            <span class="ctt__dau convo-drawer__sec-title" style="margin:0">Lịch sử xử lý</span>
            <span class="convo-drawer__count" id="convo-drawer-count">${soMuc} mục</span>
          </summary>
          <p class="hint lichsu__chu">Bàn giao, sửa · duyệt · từ chối bản nháp, đề xuất của AI — mới nhất ở trên.</p>
          <div class="lichsu__timeline" id="convo-drawer-timeline">
            ${veLichSuXuLyHtml(bo, c)}
          </div>
        </details>
      </section>

      <!-- 4. Nhật ký liên quan -->
      <section class="convo-drawer__sec convo-drawer__sec--nhatky">
        <h4 class="ctt__dau convo-drawer__sec-title" style="margin-bottom:6px">Nhật ký liên quan</h4>
        ${typeof veNhatKyHoiThoai === "function" ? veNhatKyHoiThoai(c) : ""}
      </section>`;
}

/* Bàn giao (`/lich-su-phan-cong`) và việc từ chối bản nháp (nhật ký của
 * hội thoại — chỉ cần `hoi_thoai.doc` trong kênh). Nhật ký hỏng thì dòng
 * thời gian VẪN hiện phần bàn giao, kèm một dòng nói phần nào thiếu. */
async function taiLichSuPhanCong(c) {
  const id = String(c.id);
  const khoa = khoaLichSu(c);
  state.lichSuPC = state.lichSuPC || {};
  if (state.lichSuPC[id] && state.lichSuPC[id].dangTai) return;
  state.lichSuPC[id] = { ...(state.lichSuPC[id] || {}), dangTai: true, khoa };
  let loiSuKien = "";
  try {
    const [r, nk] = await Promise.all([
      api(`/inbox/conversations/${id}/lich-su-phan-cong`),
      api(`/nhat-ky/hoi-thoai/${id}?limit=50`).catch((e) => { loiSuKien = e.message; return { items: [] }; }),
    ]);
    state.lichSuPC[id] = { items: r.items || [], suKien: nk.items || [], loiSuKien, khoa };
  } catch (e) {
    // Hỏng thì NÓI trong panel, không toast: vòng 6 giây sẽ bắn toast mãi.
    state.lichSuPC[id] = { loi: e.message, khoa };
  }
  const tl = $("#convo-drawer-timeline");
  const c2 = state.convDangMo && String(state.convDangMo.id) === id ? state.convDangMo : c;
  if (tl) {
    tl.innerHTML = veLichSuXuLyHtml(state.lichSuPC[id], c2);
    const cnt = $("#convo-drawer-count");
    if (cnt && state.lichSuPC[id].items) {
      const dx = state.deXuatDangMo && state.deXuatDangMo.id === id ? state.deXuatDangMo.ds : [];
      cnt.textContent = `${gopLichSuXuLy({ banGiao: state.lichSuPC[id].items, tin: c2.messages || [],
        deXuat: dx, suKien: state.lichSuPC[id].suKien || [] }).length} mục`;
    }
  } else if (state.openConv === id) {
    loadThread(id);
  }
}

/* Khu vực Đơn hàng trong panel bên phải Hội thoại (BA-DH-01.2):
 * chỉ tải khi mở panel hoặc làm mới sau khi tạo đơn, không gọi mỗi 6 giây. */
function _veDongDonHT(o, moChiTietDuoc) {
  const tt = o.trang_thai || "";
  const nhan = (typeof ORDER_LABEL !== "undefined" && ORDER_LABEL[tt]) || tt || "—";
  const tone = (typeof ORDER_TONE !== "undefined" && ORDER_TONE[tt]) || "plain";
  const tien = typeof vnd === "function" ? vnd(o.tong_tien) : `${Number(o.tong_tien || 0).toLocaleString("vi-VN")}đ`;
  const canhBaoErp = tt === "cho_dong_bo"
    ? '<div class="ht-don__canh">Đã giữ tồn kho · đang chờ đồng bộ ERPNext</div>' : "";
  const nutXem = moChiTietDuoc && o.id
    ? `<button type="button" class="btn btn--sm btn--ghost" data-open-order="${esc(o.id)}">Chi tiết</button>` : "";
  return `<div class="ht-don__item">
    <div class="ht-don__hang">
      <b class="ht-don__ma">${esc(o.ma_don || "Đơn mới")}</b>
      <span class="tag tag--${esc(tone)}">${esc(nhan)}</span>
    </div>
    <div class="ht-don__phu">
      <span>${esc(tien)}${o.created_at ? ` · ${esc(clock(o.created_at))}` : ""}</span>
      ${nutXem}
    </div>
    ${canhBaoErp}
  </div>`;
}

function _veDanhSachDonHTHtml(id) {
  const bo = (state.donHT && state.donHT[id]) || {};
  const xemDon = !!(state.toiQuyen && state.toiQuyen.has("don.doc"));
  const coTao = typeof coQuyenTaoDonHT === "function" && coQuyenTaoDonHT();
  const thieuKho = coTao && typeof coQuyenDocSanPhamHT === "function" && !coQuyenDocSanPhamHT();
  const ghiChuQuyen = thieuKho
    ? '<p class="hint ht-don__ghi-chu">Bạn đã có quyền tạo đơn (<code>don.tao</code>) nhưng cần thêm quyền xem sản phẩm &amp; tồn kho (<code>kho.doc</code>) để chọn sản phẩm từ danh mục.</p>' : "";
  if (!xemDon) {
    const theVua = bo.vuaTao ? _veDongDonHT(bo.vuaTao, false) : "";
    return `${ghiChuQuyen}${theVua}<p class="hint ht-don__ghi-chu">Cần quyền xem đơn hàng để hiển thị toàn bộ danh sách đơn của hội thoại này.</p>`;
  }
  if (bo.dangTai && !Array.isArray(bo.items)) return `${ghiChuQuyen}<p class="hint">Đang tải đơn hàng…</p>`;
  if (bo.loi) return `${ghiChuQuyen}<p class="ht-don__loi" role="alert">Không tải được đơn hàng: ${esc(bo.loi)}</p>`;
  const ds = Array.isArray(bo.items) ? bo.items : [];
  if (!ds.length) return `${ghiChuQuyen}<p class="hint">Chưa có đơn hàng nào trong hội thoại này.</p>`;
  return `${ghiChuQuyen}<div class="ht-don__ds">${ds.map((o) => _veDongDonHT(o, true)).join("")}</div>`;
}

function veMucDonHangHT(c) {
  if (typeof htHopLeTaoDon !== "function" || !htHopLeTaoDon(c)) return "";
  const xemDon = !!(state.toiQuyen && state.toiQuyen.has("don.doc"));
  const coTao = typeof coQuyenTaoDonHT === "function" && coQuyenTaoDonHT();
  if (!xemDon && !coTao) return "";
  const id = String(c.id);
  state.donHT = state.donHT || {};
  const bo = state.donHT[id];
  if (xemDon && (!bo || (!bo.dangTai && !bo.daTai))) taiDonHoiThoai(id, false);
  const soDon = bo && Array.isArray(bo.items) ? bo.items.length : null;
  const nutTao = typeof hienNutTaoDonHT === "function" && hienNutTaoDonHT(c)
    ? `<button type="button" class="btn btn--sm btn--primary" data-tao-don-ht="${esc(id)}">+ Tạo đơn</button>` : "";
  return `<section class="convo-drawer__sec" id="convo-drawer-don-sec">
    <div class="ht-don__dau">
      <div class="ht-don__tieu">
        <h4 class="ctt__dau convo-drawer__sec-title" style="margin:0">Đơn hàng</h4>
        ${soDon !== null ? `<span class="convo-drawer__count" id="convo-drawer-don-count">${soDon} đơn</span>` : ""}
      </div>
      ${nutTao}
    </div>
    <div id="convo-drawer-don-list">${_veDanhSachDonHTHtml(id)}</div>
  </section>`;
}

async function taiDonHoiThoai(cid, ep = false) {
  const id = String(cid || "");
  if (!id) return;
  if (!(state.toiQuyen && state.toiQuyen.has("don.doc"))) {
    // Nhân viên có `don.tao` nhưng không có `don.doc`: vẽ ngay đơn vừa tạo (`bo.vuaTao`)
    // khi panel Chi tiết đang mở sẵn.
    if (state.moChiTietHT === id) {
      const ds = $("#convo-drawer-don-list");
      if (ds) ds.innerHTML = _veDanhSachDonHTHtml(id);
    }
    return;
  }
  state.donHT = state.donHT || {};
  const cu = state.donHT[id] || {};
  if (cu.dangTai && !ep) return;
  const lan = (cu.lan || 0) + 1;
  state.donHT[id] = { ...cu, dangTai: true, loi: "", lan };
  try {
    const rows = await api(`/orders?conversation_id=${encodeURIComponent(id)}&limit=20`);
    if (!state.donHT[id] || state.donHT[id].lan !== lan) return;
    state.donHT[id] = { ...state.donHT[id], dangTai: false, daTai: true, loi: "", items: Array.isArray(rows) ? rows : [] };
  } catch (e) {
    if (!state.donHT[id] || state.donHT[id].lan !== lan) return;
    state.donHT[id] = { ...state.donHT[id], dangTai: false, daTai: true, loi: e.message || "Lỗi tải danh sách đơn" };
  }
  if (state.moChiTietHT === id) {
    const ds = $("#convo-drawer-don-list");
    if (ds) ds.innerHTML = _veDanhSachDonHTHtml(id);
    const items = state.donHT[id]?.items;
    const dem = $("#convo-drawer-don-count");
    if (dem && Array.isArray(items)) dem.textContent = `${items.length} đơn`;
    else if (Array.isArray(items) && $("#convo-drawer-don-sec .ht-don__tieu")) {
      const sp = document.createElement("span");
      sp.id = "convo-drawer-don-count";
      sp.className = "convo-drawer__count";
      sp.textContent = `${items.length} đơn`;
      $("#convo-drawer-don-sec .ht-don__tieu").appendChild(sp);
    }
  }
}

/* "Giao cho…" — chọn người (và nhóm) trong danh sách máy chủ trả về, theo
 * ĐÚNG luật `can_assign`. Nhân viên thường không có quyền giao người khác
 * thì không thấy nút: một danh sách bấm vào chỉ nhận 403 là bẫy. */
async function giaoHoiThoai(c) {
  let ds;
  try {
    ds = await api(`/inbox/conversations/${c.id}/nguoi-nhan-duoc`);
  } catch (e) { toast(e.message, true); return; }
  if (!ds.co_the_giao_khac) {
    toast("Giao cho người khác cần quyền quản lý kênh. Bạn vẫn tự nhận được.", true);
    return;
  }
  const d = await hoiHop({
    tieu_de: "Giao hội thoại",
    phu: "Người nhận phải là thành viên kênh; chọn nhóm thì người nhận phải thuộc nhóm đó.",
    truong: [
      { name: "assignee_id", label: "Giao cho", type: "select", required: true,
        value: c.assigned_to || "",
        options: ds.nguoi.map((n) => ({ value: n.id,
          label: `${n.ten}${n.dang_giu ? ` (đang giữ ${n.dang_giu})` : ""}` })) },
      { name: "team_id", label: "Nhóm", type: "select", value: c.assigned_team_id || "",
        options: [{ value: "", label: "— Không theo nhóm —" },
          ...ds.nhom.map((t) => ({ value: t.id, label: t.ten }))] },
      { name: "reason", label: "Lý do", required: true, maxlength: 500,
        value: "Bàn giao cho người phụ trách" },
    ],
    nut: "Giao",
  });
  if (!d) return;
  try {
    await api(`/inbox/conversations/${c.id}/takeover`, {
      method: "POST",
      body: JSON.stringify({
        assignee_id: d.assignee_id, team_id: d.team_id || null,
        expected_version: c.version || 1, reason: d.reason,
      }),
    });
    const ten = (ds.nguoi.find((n) => String(n.id) === String(d.assignee_id)) || {}).ten;
    toast(`Đã giao cho ${ten || "người nhận"}.`);
    if (state.lichSuPC) delete state.lichSuPC[String(c.id)];
    refresh();
  } catch (e) { toast(e.message, true); }
}

function dongChiTietHT() {
  state.moChiTietHT = null;
  state.vuaMoChiTietHT = null;
  const d = $("#convo-drawer");
  const b = $("#convo-drawer-backdrop");
  if (d) d.remove();
  if (b) b.remove();
}

function moChiTietHT(id) {
  dongChiTietHT();
  state.moChiTietHT = id;
  state.vuaMoChiTietHT = id;
  const c = state.convDangMo;
  if (c && String(c.id) === id && $("#convdetail")) {
    const nguoiGiu = c.mode === "human" ? (c.assigned_to ? String(c.assigned_to) : "") : "";
    const laCuaToi = !!nguoiGiu && nguoiGiu === String(state.toiId || "");
    const html = veChiTietHoiThoai(c, laCuaToi);
    state.vuaMoChiTietHT = null;
    if (html) {
      const t = document.createElement("div");
      t.innerHTML = html;
      while (t.firstChild) {
        $("#convdetail").appendChild(t.firstChild);
      }
      const d = $("#convo-drawer");
      if (d) {
        d.addEventListener("animationend", () => d.classList.remove("is-animating"), { once: true });
      }
      if (state.donHT && state.donHT[id] && state.donHT[id].daTai && !state.donHT[id].dangTai) {
        taiDonHoiThoai(id, true);
      }
      return;
    }
  }
  loadThread(id);
}

document.addEventListener("click", (ev) => {
  const nut = ev.target.closest("[data-chi-tiet-tin]");
  if (nut) {
    state.chiTietTin = state.chiTietTin || new Set();
    const mid = nut.dataset.chiTietTin;
    if (state.chiTietTin.has(mid)) state.chiTietTin.delete(mid); else state.chiTietTin.add(mid);
    if (state.openConv) loadThread(state.openConv);
    return;
  }
  if (ev.target.closest("#btn-chitiet-ht") && state.openConv) {
    const id = String(state.openConv);
    if (state.moChiTietHT === id) {
      dongChiTietHT();
    } else {
      moChiTietHT(id);
    }
    return;
  }
  if (ev.target.closest("#btn-dong-chitiet-ht") || ev.target.closest("#convo-drawer-backdrop")) {
    dongChiTietHT();
    return;
  }
  const nutMoDon = ev.target.closest("#convo-drawer-don-list [data-open-order]");
  if (nutMoDon) {
    const oid = nutMoDon.dataset.openOrder;
    if (oid && typeof doiMan === "function") {
      doiMan("donhang");
      if (typeof dhTaiChiTiet === "function") dhTaiChiTiet(oid, true);
    }
    return;
  }
  if (ev.target.closest("#btn-giao") && state.convDangMo) {
    state.moHanhDong = null;   // nút nằm trong menu "⋯" — đóng nó lại
    giaoHoiThoai(state.convDangMo);
  }
});

document.addEventListener("toggle", (ev) => {
  const d = ev.target;
  if (!d || !d.dataset || !d.dataset.bgId) return;
  state.moBanGiao = state.moBanGiao || {};
  state.moBanGiao[d.dataset.bgId] = d.open;
}, true);

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && state.moChiTietHT) {
    dongChiTietHT();
  }
});

/* ---------------- Bộ lọc hộp thư ----------------
 * Kênh, người giữ (tôi / chưa ai nhận / một người), riêng hay nhóm, quá hạn
 * SLA. API đã nhận kênh và người giữ từ lâu mà màn hình không dùng: người
 * trực muốn xem "việc của tôi" phải cuộn cả danh sách. */
state.convLoc = state.convLoc || {
  kenh: "", giu: "", loai: "", sla: false, doc: "", nhanHoiThoai: [], nhanKhach: [],
};

function _locNhanMang(v) {
  return Array.isArray(v) ? v.filter(Boolean).map(String) : [];
}

function chuoiLocHopThu() {
  const l = state.convLoc || {};
  let q = "";
  if (l.kenh) q += `&channel=${encodeURIComponent(l.kenh)}`;
  if (l.giu === "chua_giao") q += "&chua_giao=true";
  else if (l.giu === "toi" && state.toiId) q += `&assignee_id=${encodeURIComponent(state.toiId)}`;
  else if (l.giu && l.giu !== "toi") q += `&assignee_id=${encodeURIComponent(l.giu)}`;
  if (l.loai) q += `&loai=${encodeURIComponent(l.loai)}`;
  if (l.sla) q += "&qua_han_sla=true";
  if (l.doc === "chua_doc" || l.doc === "da_doc") q += `&trang_thai_doc=${encodeURIComponent(l.doc)}`;
  _locNhanMang(l.nhanHoiThoai).forEach((id) => {
    q += `&nhan_hoi_thoai_id=${encodeURIComponent(id)}`;
  });
  _locNhanMang(l.nhanKhach).forEach((id) => {
    q += `&nhan_khach_id=${encodeURIComponent(id)}`;
  });
  return q;
}

function dangLocHopThu() {
  const l = state.convLoc || {};
  return !!(l.kenh || l.giu || l.loai || l.sla || l.doc
    || _locNhanMang(l.nhanHoiThoai).length || _locNhanMang(l.nhanKhach).length);
}

/* Danh sách nền tảng tiếp nhận cho ô Kênh tiếp nhận — nạp MỘT lần mỗi phiên trang. */
async function napBoLocHopThu() {
  if (state.boLocDaNap || !$("#loc-kenh")) return;
  state.boLocDaNap = true;
  let d;
  try { d = await api("/inbox/bo-loc"); } catch (e) {
    state.boLocDaNap = false;
    console.warn("Không nạp được bộ lọc hộp thư", e);
    return;
  }
  const dsNt = Array.isArray(d.nen_tang)
    ? d.nen_tang
    : [...new Map((d.kenh || []).map((k) => [k.channel, { ma: k.channel, ten: tenKenhTiepNhan(k.channel) }])).values()];
  $("#loc-kenh").innerHTML = '<option value="">Kênh tiếp nhận</option>' + dsNt.map((k) =>
    `<option value="${esc(k.ma)}">${esc(k.ten)}</option>`).join("");
  $("#loc-kenh").value = state.convLoc.kenh;
}

/* Gắn TỪNG ô bằng id viết đủ: `tests/test_nut_chet.py` tìm "#loc-…" trong
 * app.js để biết ô có người nghe — ghép chuỗi id là ô trông như nút chết. */
function ganLoc(o, khoa) {
  o?.addEventListener("change", (ev) => {
    state.convLoc[khoa] = ev.target.value;
    loadConversations();
  });
}
ganLoc($("#loc-kenh"), "kenh");
ganLoc($("#loc-loai"), "loai");
/* ---------------- Ngăn bên: căn cứ đầy đủ & chi tiết lượt xử lý ----------------
 *
 * UX-16-01 và MD-UX-18-02. Hai thứ dài — căn cứ đầy đủ của một câu trả lời,
 * và cả một lượt AI từ tin khách tới bản nháp — mở trong MỘT ngăn bên phải
 * (điện thoại: tấm trượt từ dưới), không bung giữa luồng tin.
 *
 * Ngăn gắn vào <body>, KHÔNG vào #convdetail: khung hội thoại dựng lại bằng
 * innerHTML mỗi lần làm mới (SSE hoặc nhịp 6 giây), và một ngăn nằm trong đó
 * sẽ biến mất giữa lúc người trực đang đọc. Nội dung là ảnh chụp lúc bấm —
 * căn cứ của một tin đã gửi không đổi theo thời gian.
 *
 * Tệp riêng vì 19-trach-nhiem.js đã dài; `19b` để đóng gói nằm ngay sau nó.
 */

function moNganPhu({ tieu_de, phu = "", html }) {
  dongNganPhu();
  const nen = document.createElement("div");
  nen.className = "ngan-phu-nen";
  nen.id = "nganPhuNen";
  const n = document.createElement("aside");
  n.className = "ngan-phu";
  n.id = "nganPhu";
  n.setAttribute("role", "dialog");
  n.setAttribute("aria-modal", "true");
  n.setAttribute("aria-labelledby", "nganPhuTieu");
  n.innerHTML = `<div class="ngan-phu__dau">
      <div class="ngan-phu__chu"><h3 class="ngan-phu__tieu" id="nganPhuTieu">${esc(tieu_de)}</h3>
        ${phu ? `<span class="ngan-phu__phu">${esc(phu)}</span>` : ""}</div>
      <button type="button" class="btn btn--sm btn--ghost" data-ngan-phu-dong aria-label="Đóng" title="Đóng (Esc)">✕ Đóng</button>
    </div>
    <div class="ngan-phu__than" id="nganPhuThan">${html}</div>`;
  document.body.append(nen, n);
  // Mỗi lần mở một mã mới: kết quả tải về muộn của lần mở TRƯỚC không được
  // đè lên ngăn đang hiện nội dung khác.
  state.nganPhuMa = (state.nganPhuMa || 0) + 1;
  $("[data-ngan-phu-dong]", n)?.focus();
  return state.nganPhuMa;
}

function capNhatNganPhu(ma, html) {
  const than = $("#nganPhuThan");
  if (than && state.nganPhuMa === ma) than.innerHTML = html;
}

function dongNganPhu() {
  $("#nganPhu")?.remove();
  $("#nganPhuNen")?.remove();
}

document.addEventListener("click", (ev) => {
  if (ev.target.closest("[data-ngan-phu-dong]") || ev.target.id === "nganPhuNen") dongNganPhu();
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && $("#nganPhu")) dongNganPhu();
});

/* ---------------- Một lượt AI, theo thứ tự xảy ra ----------------
 * Tin khách → tra tài liệu → gọi công cụ → kiểm chính sách → bản nháp /
 * phê duyệt, rồi nhật ký thô của từng bước (gấp lại). Hàm THUẦN — test
 * chạy thật bằng node trên một lượt mẫu.
 *
 * Nguồn: `/api/nhat-ky/hoi-thoai/{cid}/luot/{luot_id}` — máy chủ chặn theo
 * kênh của người xem VÀ chặn lượt không thuộc hội thoại trong đường dẫn, nên
 * nhân viên trực xem được lượt của khách mình mà không cần quyền nhật ký cả
 * cửa hàng. */
function veLuotXuLy(l) {
  if (!l) return '<p class="empty">Không có dữ liệu lượt này.</p>';
  const tl = l.tra_loi || [];
  const dv = (tl[0] && tl[0].dau_vet) || {};
  const buocLuot = (so, ten, tt, than) => `<li class="luot__buoc luot__buoc--${tt}">
      <span class="luot__so" aria-hidden="true">${so}</span>
      <div class="luot__noi"><h4 class="luot__ten">${ten}</h4>${than}</div></li>`;

  const khach = l.tin_khach
    ? `<span class="msg__meta">${esc(gioTin(l.tin_khach.luc))}</span>
       <p class="luot__chu">${esc(l.tin_khach.noi_dung || "(không đọc được nội dung)")}</p>`
    : '<p class="hint">Không tìm thấy tin khách mở đầu lượt.</p>';

  const nguon = sapXepNguon(dv.tri_thuc || []);
  const raG = nguon.length
    ? `<p class="hint">${nguon.length} đoạn tài liệu, xếp theo mức khớp</p><ol class="nguon-ds">${nguon.map((t, i) => `<li class="nguon">
        <div class="nguon__dau"><span class="nguon__hang">${i + 1}</span><b>${esc(t.title || "(không tên)")}</b>${
          t.version != null ? ` <span class="tag tag--plain">phiên bản ${esc(t.version)}</span>` : ""}</div>
        ${veTrich(t.trich)}</li>`).join("")}</ol>`
    : '<p class="hint">Không trích tài liệu nào.</p>';

  const cc = dv.cong_cu || [];
  const congCu = cc.length
    ? `<ul class="ctt__ds">${cc.map((c) => `<li><details class="ctt__toan"><summary><b>${esc(c.ten)}</b>${
        c.ms != null ? ` <span class="hint">${esc(c.ms)} ms</span>` : ""}</summary>
        <pre class="pre">${esc(JSON.stringify(c.ket_qua ?? null, null, 2))}</pre></details></li>`).join("")}</ul>`
      + (dv.cong_cu_bo_bot ? `<p class="hint">… và ${esc(dv.cong_cu_bo_bot)} lần gọi nữa không lưu chi tiết.</p>` : "")
    : '<p class="hint">Không gọi công cụ nào.</p>';

  const cu = dv.can_cu || {};
  const che = dv.che_do || {};
  const chinhSach = [
    cu.nhan ? dongCT("Căn cứ", `<span class="tag tag--${TAG_CAN_CU[cu.ma] || "plain"}">${esc(cu.nhan)}</span>`) : "",
    cu.huong_dan ? `<p class="hint">${esc(cu.huong_dan)}</p>` : "",
    dv.luoi ? dongCT("Lớp lưới đã bắt", esc(dv.luoi.nhan || dv.luoi.ma)) : dongCT("Lớp lưới", "không lưới nào bắt"),
    dv.chuyen_nguoi && dv.chuyen_nguoi.co ? dongCT("Chuyển người", esc(dv.chuyen_nguoi.ly_do || "")) : "",
    che.chung ? dongCT("Chế độ", esc((che.chung === "auto" ? "AI tự gửi" : "AI soạn, người duyệt")
      + (che.duyet_rieng ? " · hội thoại này bắt duyệt trước khi gửi" : ""))) : "",
  ].join("");
  const ttChinhSach = dv.luoi || (dv.chuyen_nguoi && dv.chuyen_nguoi.co) ? "canh" : "xong";

  const traLoi = tl.length ? tl.map((t) => `<div class="luot__tra-loi">
      <span class="msg__meta">${esc([gioTin(t.luc), TRANG_THAI_TIN[t.trang_thai] || t.trang_thai,
        t.sua_boi ? "sửa bởi " + t.sua_boi : "", t.duyet_boi ? "duyệt bởi " + t.duyet_boi : ""]
        .filter(Boolean).join(" · "))}</span>
      <p class="luot__chu">${esc(t.noi_dung || "")}</p></div>`).join("")
    : '<p class="hint">Lượt này không để lại câu trả lời — có thể đã chuyển người hoặc lỗi.</p>';
  const ttTraLoi = tl.some((t) => t.trang_thai === "cancelled") ? "loi"
    : tl.some((t) => t.trang_thai === "draft") ? "canh" : tl.length ? "xong" : "canh";

  const nhatKy = (l.buoc || []).length ? `<details class="ctt__toan luot__nhat-ky">
      <summary>Nhật ký các bước (${l.buoc.length})</summary>
      ${l.buoc.map((b) => `<div class="lichsu__dong"><b>${esc(b.hanh_dong)}</b>
        <span class="msg__meta">${esc(gioTin(b.luc))} · ${esc((b.trang_thai || {}).nhan || "")}${
          b.ket_qua ? " · " + esc(b.ket_qua) : ""}</span></div>`).join("")}
    </details>` : "";
  const ket = l.ket_qua ? `<p class="luot__ket">Kết thúc lượt: <b>${esc(l.ket_qua.hanh_dong || "")}</b>${
    l.ket_qua.luc ? ` · ${esc(gioTin(l.ket_qua.luc))}` : ""}</p>` : "";

  return `<ol class="luot">
      ${buocLuot(1, "Tin khách", l.tin_khach ? "xong" : "canh", khach)}
      ${buocLuot(2, "Tra tài liệu", nguon.length ? "xong" : "trong", raG)}
      ${buocLuot(3, "Gọi công cụ", cc.length ? "xong" : "trong", congCu)}
      ${buocLuot(4, "Kiểm tra chính sách", ttChinhSach, chinhSach)}
      ${buocLuot(5, "Bản nháp / phê duyệt", ttTraLoi, traLoi)}
    </ol>${ket}${nhatKy}`;
}

async function moLuotXuLy(luotId) {
  const cid = state.openConv;
  if (!cid || !luotId) return;
  const ma = moNganPhu({ tieu_de: "Chi tiết lượt xử lý",
    phu: `Lượt AI ${String(luotId).slice(0, 8)}`, html: '<p class="hint">Đang tải…</p>' });
  try {
    const l = await api(`/nhat-ky/hoi-thoai/${encodeURIComponent(cid)}/luot/${encodeURIComponent(luotId)}`);
    capNhatNganPhu(ma, veLuotXuLy(l));
  } catch (e) {
    capNhatNganPhu(ma, `<p class="empty">Không tải được lượt xử lý: ${esc(e.message)}</p>`);
  }
}

document.addEventListener("click", (ev) => {
  const luot = ev.target.closest("[data-xem-luot]");
  if (luot) { moLuotXuLy(luot.dataset.xemLuot); return; }
  const cc = ev.target.closest("[data-can-cu-day-du]");
  if (!cc) return;
  const c = state.convDangMo;
  const m = c && (c.messages || []).find((x) => String(x.id) === cc.dataset.canCuDayDu);
  if (!m) { toast("Tin này không còn trong hội thoại đang mở.", true); return; }
  const dv = m.dau_vet_ai || {};
  moNganPhu({
    tieu_de: m.delivery_status === "draft" ? "Căn cứ của bản nháp AI" : "Căn cứ của câu trả lời",
    phu: [gioTin(m.created_at), TRANG_THAI_TIN[m.delivery_status] || ""].filter(Boolean).join(" · "),
    html: veCanCuDayDu(m) + (dv.luot_id ? `<div class="ctt__nut">
      <button type="button" class="btn btn--sm btn--ghost" data-xem-luot="${esc(dv.luot_id)}">Xem chi tiết lượt xử lý</button></div>` : ""),
  });
});
/* ---------------- Nhãn động (mục 3 của bảng việc) ---------------- */
/* MỘT danh mục, HAI loại độc lập (migration 0056, agent/core/nhan.py):
 *   nhãn KHÁCH     mô tả con người, gắn ở Customer 360, đi theo hồ sơ.
 *   nhãn HỘI THOẠI mô tả một vụ việc, gắn bằng nút "+ Nhãn" dưới tên khách
 *                  trên đầu hội thoại; KHÔNG thay trạng thái xử lý.
 * Nhãn đã ngừng không có trong ô chọn, nhưng chỗ đã gắn vẫn hiện (chip xám
 * "Ngừng dùng", xem `chipNhan`) —
 * ngừng dùng là thôi gắn MỚI, không phải xoá khỏi lịch sử.
 *
 * Mọi hộp nhập đi qua `hoiHop` chứ không là ô trong panel: vòng làm mới 6
 * giây dựng lại panel, chữ đang gõ trong đó sẽ mất. */

const LOAI_NHAN = {
  khach: { ten: "Nhãn khách hàng", duong: "/nhan/khach",
           giai_thich: "Mô tả con người, sống lâu: khách sỉ, da nhạy cảm. Gắn ở Customer 360." },
  hoi_thoai: { ten: "Nhãn hội thoại", duong: "/nhan/hoi-thoai",
               giai_thich: "Mô tả một vụ việc: chờ hàng về, khiếu nại ship. Gắn trên hội thoại; không thay trạng thái xử lý." },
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

/* Nhãn đã ngừng hiện MỘT kiểu ở mọi nơi (UX-06-01): chip nền xám viền
 * đứt, kèm chữ "Ngừng dùng" — không gạch ngang. Gạch ngang đọc như "đã gỡ"
 * hay "sai", trong khi nhãn vẫn GẮN đó và vẫn lọc được; chỉ là không gắn
 * MỚI được. Màu gốc bỏ đi vì chính màu là thứ người ta quét mắt tìm — nhãn
 * ngừng không được trông y hệt nhãn đang dùng. */
const GOI_Y_NGUNG = "Ngừng dùng — không gắn mới được; chỗ đã gắn giữ nguyên và vẫn lọc được";

/* Một chip nhãn. `go` = { loai, dich } thì có nút × gỡ. */
function chipNhan(n, go) {
  const mau = _mauNhan(n.mau);
  const ngung = n.dang_dung === false;
  const nut = go
    ? `<button type="button" class="nhan__go" data-nhan-go="${esc(n.id)}" data-nhan-loai="${esc(go.loai)}"
        data-nhan-dich="${esc(go.dich)}" aria-label="Gỡ nhãn ${esc(n.ten)}">×</button>`
    : "";
  if (ngung) {
    return `<span class="nhan is-ngung" title="${esc(n.ten)} — ${esc(GOI_Y_NGUNG)}">${esc(n.ten)}<span
      class="nhan__ngung">Ngừng dùng</span>${nut}</span>`;
  }
  return `<span class="nhan nhan--mau" style="--nhan-nen:${mau};--nhan-chu:${mauChuNhan(mau)}"
    title="${esc(n.ten)}">${esc(n.ten)}${nut}</span>`;
}

/* Chip ở dòng danh sách hội thoại. Phản hồi cũ chỉ có `nhan` (tên). */
function chipNhanDong(c) {
  const ds = Array.isArray(c.nhan_chi_tiet) ? c.nhan_chi_tiet
    : (c.nhan || []).map((t) => ({ id: "", ten: t, mau: MAU_NHAN_MAC_DINH }));
  return ds.length ? `<span class="row__nhan">${ds.map((n) => chipNhan(n)).join("")}</span>` : "";
}

/* Hàng nhãn dưới tên khách trên đầu hội thoại (mục 6.3). Chỉ nhãn HỘI
 * THOẠI: nhãn khách sống ở Customer 360 (mục 6.4), không lặp lại ở đây. */
function nhanHoiThoaiHtml(c) {
  // Gắn/gỡ nhãn hội thoại đi theo `hoi_thoai.ghi_chu` (migration 0058) — cùng
  // quyền máy chủ đòi ở POST/DELETE .../nhan.
  const sua = state.toiQuyen && state.toiQuyen.has("hoi_thoai.ghi_chu");
  const ds = c.nhan_chi_tiet || [];
  return `${ds.map((n) => chipNhan(n, sua ? { loai: "hoi_thoai", dich: c.id } : null)).join("")}
    ${sua ? `<button type="button" class="btn btn--sm btn--ghost" data-nhan-them="hoi_thoai"
      data-nhan-dich="${esc(c.id)}">+ Nhãn</button>` : ""}`;
}

/* Khối nhãn khách trong Customer 360 (mục 6.4): nút + Nhãn cùng hàng tiêu đề, căn phải. */
function nhanKhachHtml(contact) {
  const sua = state.toiQuyen && state.toiQuyen.has("khach.sua");
  const ds = contact.nhan || [];
  return `<div class="kh-sec__head">
    <h3 class="subhead">Nhãn khách hàng</h3>
    ${sua ? `<button type="button" class="btn btn--sm btn--ghost" data-nhan-them="khach"
      data-nhan-dich="${esc(contact.id)}">+ Nhãn</button>` : ""}
  </div>
  <div class="profile-tags" id="contact-nhan">${ds.length
    ? ds.map((n) => chipNhan(n, sua ? { loai: "khach", dich: contact.id } : null)).join("")
    : '<p class="kh-empty">Chưa có nhãn.</p>'}</div>`;
}

/* Hộp chọn một hoặc nhiều nhãn ĐANG DÙNG của một loại, bỏ những nhãn đã gắn. */
async function chonNhan(loai, daGan = []) {
  const L = LOAI_NHAN[loai];
  let ds;
  try { ds = (await api(L.duong)).nhan || []; } catch (e) { toast(e.message, true); return null; }
  const daGanSet = new Set((daGan || []).map(String));
  const con = ds.filter((n) => !daGanSet.has(String(n.id)));
  if (!con.length) {
    toast(ds.length ? "Đã gắn hết các nhãn đang dùng."
      : `Chưa có ${L.ten.toLowerCase()} nào — tạo ở Cấu hình → Quản lý nhãn.`, true);
    return null;
  }
  const theoId = Object.fromEntries(con.map((n) => [String(n.id), n]));
  const d = await hoiHop({
    tieu_de: `Gắn ${L.ten.toLowerCase()}`,
    phu: `${L.giai_thich} Chọn một hoặc nhiều nhãn có sẵn trong danh mục.`,
    truong: [],
    nut: "Gắn nhãn",
    onRender: (_form, { truongBox, nutGui }) => {
      truongBox.innerHTML = `<div class="nhan-chon" role="group" aria-label="Chọn ${esc(L.ten.toLowerCase())}">
        ${con.map((n) => `
          <label class="nhan-chon__muc">
            <input type="checkbox" name="chon_nhan_${esc(n.id)}" value="${esc(n.id)}">
            ${chipNhan(n)}
            ${n.mo_ta ? `<span class="nhan-chon__mota">${esc(n.mo_ta)}</span>` : ""}
          </label>`).join("")}
      </div>`;
      const capNhat = () => {
        const so = $$('input[type="checkbox"]:checked', truongBox).length;
        nutGui.disabled = so === 0;
        nutGui.textContent = so > 0 ? `Gắn ${so} nhãn` : "Gắn nhãn";
      };
      capNhat();
      truongBox.addEventListener("change", capNhat);
      return () => truongBox.removeEventListener("change", capNhat);
    },
  });
  if (!d) return null;
  const ids = [...new Set(Object.values(d).map(String).filter((id) => theoId[id]))];
  if (!ids.length) return null;
  return { ids, theoId };
}

function _napLaiSauNhan(loai, dich) {
  if (loai === "hoi_thoai") return loadConversations();
  if (typeof loadContactDetail === "function") return loadContactDetail(dich);
}

document.addEventListener("click", async (ev) => {
  const them = ev.target.closest("[data-nhan-them]");
  const go = ev.target.closest("[data-nhan-go]");
  if (!them && !go) return;
  const el = them || go;
  const loai = el.dataset.nhanThem || el.dataset.nhanLoai;
  const dich = el.dataset.nhanDich;
  const goc = loai === "hoi_thoai" ? `/inbox/conversations/${dich}/nhan` : `/contacts/${dich}/nhan`;
  try {
    if (them) {
      const khung = el.parentElement;
      const daGan = $$("[data-nhan-go]", khung).map((b) => b.dataset.nhanGo);
      const chon = await chonNhan(loai, daGan);
      if (!chon || !chon.ids || !chon.ids.length) return;
      const thanhCong = [];
      const thatBai = [];
      for (const nid of chon.ids) {
        const ten = (chon.theoId[nid] && chon.theoId[nid].ten) || nid;
        try {
          await api(goc, { method: "POST", body: JSON.stringify({ nhan_id: nid }) });
          thanhCong.push(ten);
        } catch (e) {
          thatBai.push(`${ten} (${e.message})`);
        }
      }
      if (thanhCong.length && !thatBai.length) {
        toast(thanhCong.length === 1
          ? `Đã gắn nhãn «${thanhCong[0]}».`
          : `Đã gắn ${thanhCong.length} nhãn: ${thanhCong.join(", ")}.`);
      } else if (thanhCong.length && thatBai.length) {
        toast(`Đã gắn: ${thanhCong.join(", ")}. Không gắn được: ${thatBai.join("; ")}.`, true);
      } else if (thatBai.length) {
        toast(`Không gắn được nhãn: ${thatBai.join("; ")}.`, true);
      }
      if (!thanhCong.length) return;
    } else {
      await api(`${goc}/${encodeURIComponent(el.dataset.nhanGo)}`, { method: "DELETE" });
      toast("Đã gỡ nhãn.");
    }
    await _napLaiSauNhan(loai, dich);
  } catch (e) { toast(e.message, true); }
});

/* ---------------- Quản lý nhãn (Cấu hình chung → tab "Quản lý nhãn") ---------------- */
/* Đăng ký như một mô-đun gắn được: khung tab (01b-dieu-huong.js `ganKhe`)
 * gọi `GAN_TAB['cc-nhan'](khung)` một lần, lần đầu tab hiện ra. */
window.GAN_TAB = window.GAN_TAB || {};
GAN_TAB["cc-nhan"] = (el) => moQuanLyNhan(el);

async function moQuanLyNhan(el) {
  if (!el) return;
  if (!el.dataset.nhanGan) {
    el.dataset.nhanGan = "1";
    el.addEventListener("click", (ev) => _bamQuanLyNhan(el, ev));
    el.closest(".tabpanel")?.addEventListener("tab:hien", () => _veQuanLyNhan(el));
  }
  await _veQuanLyNhan(el);
}

async function _veQuanLyNhan(el) {
  if (typeof coQuyen === "function" && !coQuyen("cau_hinh.doc")) {
    el.innerHTML = '<p class="empty">Bạn không có quyền xem danh mục nhãn (cần quyền <code>cau_hinh.doc</code>).</p>';
    return;
  }
  let d;
  try { d = await api("/nhan"); }
  catch (e) { el.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
  el._nhan = d;
  const sua = state.toiQuyen && state.toiQuyen.has("cau_hinh.sua");
  const khoi = Object.keys(LOAI_NHAN).map((loai) => {
    const L = LOAI_NHAN[loai];
    const ds = d.nhan.filter((n) => n.loai === loai);
    const dong = ds.map((n) => {
      const dung = Number(n.so_khach || 0) + Number(n.so_hoi_thoai || 0) + Number(n.so_quy_tac || 0);
      const noi = loai === "khach" ? `${n.so_khach} khách` : `${n.so_hoi_thoai} hội thoại`;
      return `<div class="row${n.dang_dung ? "" : " is-ngung"}">
        <span class="row__body">
          <span class="row__title">${chipNhan(n)}</span>
          ${n.mo_ta ? `<span class="row__sub">${esc(n.mo_ta)}</span>` : ""}
          <span class="row__sub">Đang gắn: ${esc(noi)}${n.so_quy_tac ? ` · ${n.so_quy_tac} quy tắc tự động` : ""}</span>
        </span>
        ${sua ? `<span class="row__side">
          <button type="button" class="btn btn--sm" data-nl-sua="${esc(n.id)}">Sửa</button>
          <button type="button" class="btn btn--sm" data-nl-trang-thai="${esc(n.id)}"
            data-dang-dung="${n.dang_dung ? "1" : ""}">${n.dang_dung ? "Ngừng sử dụng" : "Dùng lại"}</button>
          ${dung ? "" : `<button type="button" class="btn btn--sm btn--halt" data-nl-xoa="${esc(n.id)}"
            title="Chỉ xoá được nhãn chưa từng dùng">Xoá</button>`}
        </span>` : ""}
      </div>`;
    }).join("");
    return `<section class="quan-ly-nhan__loai">
      <h3 class="subhead">${esc(L.ten)}
        ${sua ? `<button type="button" class="btn btn--sm btn--primary" data-nl-them="${loai}">+ Thêm nhãn</button>` : ""}</h3>
      <p class="panel__note">${esc(L.giai_thich)}</p>
      <div class="rows">${dong || '<p class="empty">Chưa có nhãn nào.</p>'}</div>
    </section>`;
  }).join("");
  const html = `<div class="quan-ly-nhan">${khoi}</div>`;
  // Chỉ thay khi đổi: trang Cấu hình làm mới 6 giây một lần, thay lại cả
  // khối là nút đang được rê chuột nhấp nháy.
  if (el.innerHTML !== html) el.innerHTML = html;
}

function _truongNhan(n, bangMau, soDaCo) {
  const mau = n ? n.mau : bangMau[soDaCo % bangMau.length];
  return [
    { name: "ten", label: "Tên nhãn", required: true, maxlength: 80, value: n ? n.ten : "" },
    { name: "mau", label: "Màu", type: "color", value: mau,
      hint: "chữ trên nhãn tự chọn trắng hoặc đậm cho dễ đọc" },
    { name: "mo_ta", label: "Mô tả", type: "textarea", rows: 2, maxlength: 300, value: n ? n.mo_ta : "" },
    { name: "thu_tu", label: "Thứ tự", type: "number", min: 0, max: 10000, value: n ? n.thu_tu : 100,
      hint: "số nhỏ đứng trước trong ô chọn" },
  ];
}

async function _bamQuanLyNhan(el, ev) {
  const b = ev.target.closest("[data-nl-them], [data-nl-sua], [data-nl-trang-thai], [data-nl-xoa]");
  if (!b) return;
  const d = el._nhan || { nhan: [], bang_mau: [MAU_NHAN_MAC_DINH] };
  const tim = (id) => d.nhan.find((n) => n.id === id);
  try {
    if (b.dataset.nlThem) {
      const loai = b.dataset.nlThem;
      const v = await hoiHop({ tieu_de: `Thêm ${LOAI_NHAN[loai].ten.toLowerCase()}`,
        phu: LOAI_NHAN[loai].giai_thich,
        truong: _truongNhan(null, d.bang_mau, d.nhan.filter((n) => n.loai === loai).length), nut: "Tạo nhãn" });
      if (!v) return;
      await api("/nhan", { method: "POST", body: JSON.stringify({
        loai, ten: v.ten, mau: v.mau, mo_ta: v.mo_ta || "", thu_tu: Number(v.thu_tu || 100) }) });
      toast("Đã tạo nhãn.");
    } else if (b.dataset.nlSua) {
      const n = tim(b.dataset.nlSua);
      if (!n) return;
      const v = await hoiHop({ tieu_de: `Sửa nhãn «${n.ten}»`,
        phu: "Đổi tên hay màu là đổi ở MỌI chỗ đang gắn nhãn này. Không đổi được loại nhãn.",
        truong: _truongNhan(n, d.bang_mau, 0), nut: "Lưu" });
      if (!v) return;
      await api(`/nhan/${n.id}`, { method: "PUT", body: JSON.stringify({
        ten: v.ten, mau: v.mau, mo_ta: v.mo_ta || "", thu_tu: Number(v.thu_tu || 100) }) });
      toast("Đã lưu nhãn.");
    } else if (b.dataset.nlTrangThai) {
      const n = tim(b.dataset.nlTrangThai);
      if (!n) return;
      if (b.dataset.dangDung) {
        const ok = await hoiHop({ tieu_de: `Ngừng sử dụng «${n.ten}»?`,
          phu: "Nhãn biến khỏi ô chọn, không gắn mới được. Chỗ đã gắn GIỮ NGUYÊN (chip xám ghi «Ngừng dùng»), lịch sử vẫn đọc được tên. Bật lại lúc nào cũng được.",
          nut: "Ngừng sử dụng", nguy_hiem: true });
        if (!ok) return;
        const r = await api(`/nhan/${n.id}/ngung`, { method: "POST" });
        toast(r.canh_bao || "Đã ngừng sử dụng nhãn.", Boolean(r.canh_bao));
      } else {
        await api(`/nhan/${n.id}/dung-lai`, { method: "POST" });
        toast("Đã dùng lại nhãn.");
      }
    } else if (b.dataset.nlXoa) {
      const n = tim(b.dataset.nlXoa);
      if (!n) return;
      const ok = await hoiHop({ tieu_de: `Xoá nhãn «${n.ten}»?`,
        phu: "Chỉ xoá được nhãn CHƯA từng gắn ở đâu (tạo nhầm). Nhãn đã dùng thì hãy Ngừng sử dụng.",
        nut: "Xoá", nguy_hiem: true });
      if (!ok) return;
      await api(`/nhan/${n.id}`, { method: "DELETE" });
      toast("Đã xoá nhãn.");
    }
    await _veQuanLyNhan(el);
  } catch (e) { toast(e.message, true); }
}

/* ---------------- Nhãn trong quy tắc tự động (mục 7.8) ---------------- */
/* Sáu ô chọn của biểu mẫu quy tắc: ô `data-qt-nhan="hoi_thoai"` chỉ có nhãn
 * hội thoại, ô `"khach"` chỉ có nhãn khách. Tên nhãn theo id giữ trong
 * `state.tenNhan` để câu mô tả quy tắc đọc được ("có nhãn Chờ hàng"). */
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

/* Chọn một id trong ô; nhãn đã ngừng (không có trong ô) thì thêm một dòng
 * "(đã ngừng)" — không thì mở sửa quy tắc là mất lặng lẽ điều kiện cũ. */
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
  return (state.tenNhan && state.tenNhan[id]) || "(nhãn ngừng dùng)";
}
/* ---------------- Kết nối & Tích hợp: hệ thống ngoài ----------------
 *
 * Khu vực "Tích hợp hệ thống ngoài" của tab: ERPNext, GHN, GHTK — mỗi dịch
 * vụ MỘT bảng riêng, đóng sẵn, chỉ mở bảng người dùng chọn (UX-08-04). Trước
 * đây mười bốn ô của ba dịch vụ trải dọc một trang, xen giữa là webhook và
 * plugin kênh; người ta sửa nhầm ô GHTK khi tưởng đang ở GHN.
 *
 * Luật trạng thái (Chưa cấu hình / Chưa kiểm tra / Thành công / Lỗi) nằm ở
 * MÁY CHỦ (agent/ket_noi_tich_hop.py). Ở đây chỉ vẽ.
 *
 * Plugin kênh KHÔNG còn vẽ ở đây: thông tin từng tài khoản của nó (xác minh
 * gần nhất, webhook, tuỳ chọn Trang) gộp vào đúng dòng tài khoản ở khu vực
 * Kênh (18a-ket-noi-tai-khoan.js) qua `state.knttTk` / `state.knttKenh` — một
 * tài khoản, một chỗ (UX-08-02). Lịch sử cấu hình sang khu vực Lịch sử
 * (22b-ket-noi-lich-su.js).
 *
 * Gắn vào khung tab qua `GAN_TAB['cc-ket-noi']` (01b-dieu-huong.js `ganKhe`).
 *
 * KHÔNG nằm trong vòng làm mới 6 giây: ô bí mật đang dán dở mà bị dựng lại
 * là khoá mất trắng, rồi người ta bấm Lưu và tưởng đã lưu. Chỉ dựng lại khi
 * người dùng thao tác (Lưu, Kiểm tra, Tải lại).
 */
window.GAN_TAB = window.GAN_TAB || {};

const KNTT_MAU = { thanh_cong: "xanh", loi: "do", chua_kiem_tra: "vang", chua_cau_hinh: "tat", tat: "tat" };
/* Bốn trạng thái dịch vụ vẽ bằng CÙNG bộ nhãn màu với trạng thái tài khoản
 * kênh (UX-08-06): người đọc học một bảng màu, không phải hai. */
const KNTT_TT = { thanh_cong: "hoat_dong", loi: "loi", chua_kiem_tra: "canh-bao", chua_cau_hinh: "chua_ket_noi" };

function knttCham(tt, nhan) {
  return `<span class="kn-cham kn-cham--${KNTT_MAU[tt] || "tat"}" title="${esc(nhan || "")}" aria-hidden="true"></span>`;
}

function knttLuc(iso) {
  return iso ? new Date(iso).toLocaleString("vi-VN") : "—";
}

function knttDongNguon(m) {
  const nguon = { csdl: "lưu trên dashboard", env: "đang dùng .env", trong: "chưa đặt" }[m.nguon] || "";
  const luuEnv = m.nguon === "env" && !m.bi_mat && String(m.hien || "").trim()
    ? ` <button type="button" class="btn btn--sm btn--ghost" data-kntt-luu-env="${esc(m.khoa)}"
         aria-label="Lưu ${esc(m.nhan || m.khoa)} vào Dashboard"
         title="Lưu giá trị hiện tại từ .env vào CSDL (Dashboard)">Lưu vào Dashboard</button>` : "";
  const xoa = m.nguon === "csdl"
    ? ` <button type="button" class="btn btn--sm btn--ghost" data-kntt-xoa="${esc(m.khoa)}"
         title="Bỏ giá trị lưu trên dashboard, quay về .env">Bỏ, dùng .env</button>` : "";
  const sua = m.sua_boi ? ` · sửa bởi ${esc(m.sua_boi)} lúc ${esc(knttLuc(m.sua_luc))}` : "";
  return `<span class="row__sub">${esc(nguon)}${sua}${luuEnv}${xoa}</span>`;
}

/* Ô nhập của một trường. Ô BÍ MẬT là password và KHÔNG có value: khi đã có
 * giá trị, khoá ô và chỉ hiện dấu chấm + "Đã lưu" + nút "Chỉnh sửa". */
function knttO(m) {
  const nhan = `${esc(m.nhan)}${m.y_nghia ? ` <em class="hint">${esc(m.y_nghia)}</em>` : ""}`;
  let o;
  if (m.chon && m.chon.length) {
    o = `<select data-kntt-khoa="${esc(m.khoa)}">${m.chon.map((c) =>
      `<option value="${esc(c)}"${c === m.hien ? " selected" : ""}>${esc(c)}</option>`).join("")}</select>`;
  } else if (m.bi_mat) {
    o = `<span data-kntt-bi-mat>
      ${m.da_dat ? `<span data-kntt-da-luu><span aria-hidden="true">••••••••</span>
        <span class="tag tag--auto">Đã lưu</span>
        <button type="button" class="btn btn--sm btn--ghost" data-kntt-sua-bi-mat
          aria-label="Chỉnh sửa ${esc(m.nhan)}">Chỉnh sửa</button></span>` : ""}
      <span data-kntt-nhap-bi-mat${m.da_dat ? " hidden" : ""}>
        <input type="password" autocomplete="off" data-kntt-khoa="${esc(m.khoa)}"
          aria-label="${esc(m.nhan)} mới"${m.da_dat ? " disabled" : ""}
          placeholder="${m.da_dat ? "Nhập giá trị mới; để trống để giữ nguyên" : "Chưa cấu hình — nhập giá trị"}">
        ${m.da_dat ? '<button type="button" class="btn btn--sm btn--ghost" data-kntt-huy-bi-mat>Hủy chỉnh sửa</button>' : ""}
      </span></span>`;
  } else {
    o = `<input type="text" autocomplete="off" data-kntt-khoa="${esc(m.khoa)}" value="${esc(m.hien || "")}">`;
  }
  return `<label class="field"><span>${nhan}</span>${o}</label>
    ${knttDongNguon(m)}`;
}

function knttThongKe(tk) {
  if (!tk || !tk.lan_cuoi) return '<span class="row__sub">Chưa nhận lời gọi nào (trong 30 ngày).</span>';
  const loi = tk.loi_cuoi
    ? `<br><span class="row__sub">Lỗi gần nhất ${esc(knttLuc(tk.loi_cuoi.luc))}${
      tk.loi_cuoi.ma_http ? ` (HTTP ${esc(tk.loi_cuoi.ma_http)})` : ""}: ${esc(tk.loi_cuoi.loi || "")}</span>` : "";
  return `<span class="row__sub">Nhận gần nhất: ${esc(knttLuc(tk.lan_cuoi))} · 24 giờ: ${
    esc(tk.dem_24h ?? 0)} lời gọi, ${esc(tk.loi_24h ?? 0)} lỗi${
    tk.tb_ms != null ? ` · xử lý TB ${esc(tk.tb_ms)} ms` : ""}</span>${loi}`;
}

function knttKetQuaKiem(k) {
  if (!k) return '<span class="row__sub">Chưa kiểm lần nào.</span>';
  const cu = k.con_hieu_luc ? "" : " — <b>đã đổi cấu hình sau lần kiểm này</b>, bấm Kiểm tra lại";
  return `<span class="row__sub">Kiểm lần cuối ${esc(knttLuc(k.luc))}${k.boi ? ` bởi ${esc(k.boi)}` : ""}: ${
    k.ok ? "✓" : "✗"} ${esc(k.chi_tiet)}${cu}</span>`;
}

function knttThongKeNgan(tk) {
  if (!tk || !tk.lan_cuoi) return '<span class="row__sub">— chưa nhận</span>';
  return `<span class="row__sub">— gần nhất ${esc(knttLuc(tk.lan_cuoi))}${
    tk.loi_24h ? `, <b>${esc(tk.loi_24h)} lỗi/24 giờ</b>` : ""}</span>`;
}

/* Bảng đang mở. MỘT lúc một bảng: mở GHTK thì GHN đóng lại, để không bao giờ
 * có hai bộ ô cùng nhãn "Token" trên màn hình. Sống qua lần dựng lại sau
 * Lưu/Kiểm tra — đóng sập ngay sau khi bấm Lưu là mất chỗ đang làm. */
let knttDvMo = null;

/* Một dịch vụ = một bảng gập. Đầu bảng chỉ có điều người vận hành cần biết
 * lúc lướt qua: tên, việc của nó, MỘT trạng thái. Webhook, bí mật URL, sự
 * kiện là chi tiết kỹ thuật — nằm trong "Chi tiết nâng cao" (UX-08-03). */
function knttTheDichVu(dv) {
  const mo = knttDvMo === dv.ma;
  const wh = dv.webhook;
  const webhook = wh ? `
    <details class="knh-nangcao kntt-webhook">
      <summary>Chi tiết nâng cao: webhook nhận vào ${knttThongKeNgan(wh.thong_ke)}</summary>
      <p><code>${esc(wh.url)}</code></p>
      <p class="row__sub">${esc(wh.xac_minh)}</p>
      ${wh.bi_mat ? `<p class="row__sub">Bí mật URL: ${wh.bi_mat.da_dat ? "đã đặt " + esc(wh.bi_mat.hien)
        : "<b>CHƯA ĐẶT — mọi webhook đang bị từ chối</b>"}. ${esc(wh.lay_bi_mat || "")}</p>` : ""}
      <p class="row__sub">Sự kiện: ${wh.su_kien.map(esc).join(", ")}</p>
      ${knttThongKe(wh.thong_ke)}
      <div class="rowbtns"><button type="button" class="btn btn--sm" data-kntt-lswh="${esc(dv.ma)}">Lịch sử nhận</button></div>
      <div data-kntt-lswh-o="${esc(dv.ma)}"></div>
    </details>` : "";
  return `<section class="kntt-the knh-dv${mo ? " is-mo" : ""}" data-kntt-dv="${esc(dv.ma)}">
    <button type="button" class="knh-dv__dau" data-knh-dv-mo="${esc(dv.ma)}" aria-expanded="${mo ? "true" : "false"}"
      aria-controls="knh-dv-${esc(dv.ma)}">
      <span class="knh-dv__ten"><b>${esc(dv.ten)}</b><small>${esc(dv.mo_ta)}</small></span>
      ${dv.kiem_duoc ? `<span class="knh-tt knh-tt--${KNTT_TT[dv.trang_thai] || "chua_ket_noi"}">${esc(dv.nhan_trang_thai)}</span>` : ""}
      <span class="knh-dv__mo">${mo ? "Đóng" : "Mở cấu hình"}</span>
    </button>
    <div class="knh-dv__than" id="knh-dv-${esc(dv.ma)}"${mo ? "" : " hidden"}>
      ${dv.ghi_chu.length ? `<ul class="knh-ghi-chu">${dv.ghi_chu.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` : ""}
      ${dv.thieu.length ? `<p class="knh-thieu"><b>Còn thiếu:</b> ${dv.thieu.map(esc).join(", ")}</p>` : ""}
      <div class="kntt-truong">${dv.truong.map(knttO).join("")}</div>
      <div class="knh-nhom-ds knh-nhom-ds--ngang">
        ${dv.kiem_duoc ? knNhomNut("Kiểm tra", "Chạy bằng giá trị đang gõ (ô trống = giá trị đang lưu). Không lưu gì.",
          `<button type="button" class="btn btn--sm" data-kntt-kiem="${esc(dv.ma)}">Kiểm tra kết nối</button>`) : ""}
        ${knNhomNut("Lưu", "Chỉ lưu ô bạn đã sửa. Có hiệu lực ngay, không cần khởi động lại.",
          `<button type="button" class="btn btn--sm btn--primary" data-kntt-luu="${esc(dv.ma)}">Lưu thay đổi</button>`)}
      </div>
      <p class="row__sub" data-kntt-kq="${esc(dv.ma)}" aria-live="polite"></p>
      ${dv.kiem_duoc ? knttKetQuaKiem(dv.kiem) : ""}
      ${webhook}
    </div>
  </section>`;
}

/* Kênh CŨ (kế thừa, khoá trong .env): còn tài khoản thì vẫn phải
 * thấy được, nhưng gập riêng ở cuối khu vực Kênh — không chen giữa kênh mới. */
function knttKenhCu(ds) {
  if (!ds.length) return "";
  return `<details class="panel knh-kenh-cu" data-kn-mo="kenh-cu"${knMo("kenh-cu")}>
    <summary class="panel__head">Kênh cũ (kế thừa) <span class="panel__note">${ds.length} plugin · cấu hình trong .env</span></summary>
    <div class="rows">${ds.map((p) => `<div class="row"><span class="row__flag row__flag--assist"></span>
      <span class="row__body"><span class="row__title">${esc(p.ten)}</span>
        <span class="row__sub">${esc(p.cach_noi)} · ${p.tai_khoan.map((t) => esc(t.display_name)).join(", ") || "không có tài khoản"}</span></span></div>`).join("")}</div>
  </details>`;
}

function knttBangWebhook(d) {
  const goi = d.goi_vao.map((r) => `<tr><td>${esc(knttLuc(r.nhan_luc))}</td><td>${esc(r.phuong_thuc)}</td>
    <td>${esc(r.ma_http)}</td><td>${esc(r.thoi_gian_ms)} ms</td><td>${esc(r.loi || "")}</td></tr>`).join("");
  const tin = (d.tin_da_nhan || []).map((r) => `<tr><td>${esc(knttLuc(r.received_at))}</td><td>${esc(r.status)}</td>
    <td>${esc(r.attempts)}</td><td>${r.xu_ly_ms != null ? esc(r.xu_ly_ms) + " ms" : "—"}</td><td>${esc(r.last_error || "")}</td></tr>`).join("");
  return `<div class="kntt-bang">
    <p class="row__sub"><b>Lời gọi vào</b> (cả lời bị từ chối)</p>
    ${goi ? `<table><thead><tr><th>Lúc</th><th>PT</th><th>HTTP</th><th>Thời gian</th><th>Lỗi</th></tr></thead><tbody>${goi}</tbody></table>`
      : '<p class="empty">Chưa có lời gọi nào.</p>'}
    ${d.tin_da_nhan ? `<p class="row__sub"><b>Tin đã nhận vào hộp thư</b></p>
    ${tin ? `<table><thead><tr><th>Lúc</th><th>Trạng thái</th><th>Lần thử</th><th>Xử lý</th><th>Lỗi</th></tr></thead><tbody>${tin}</tbody></table>`
      : '<p class="empty">Chưa có tin nào.</p>'}` : ""}
  </div>`;
}

/* ---------------- gom giá trị, lưu, kiểm ---------------- */

/* Gom ô trong MỘT thẻ. `chiDaSua`: khi Lưu chỉ gửi ô người dùng đã đổi —
 * gửi cả ô có sẵn giá trị máy chủ là ghi lại y nguyên và đếm "đã lưu" sai. */
function knttGom(the, chiDaSua) {
  const ra = {};
  $$("[data-kntt-khoa]", the).forEach((o) => {
    if (o.disabled || o.closest("[hidden]")) return;
    if (chiDaSua && !_oDaSua(o)) return;
    const v = (o.value || "").trim();
    if (v) ra[o.dataset.knttKhoa] = v;
  });
  return ra;
}

async function knttLuu(the, ma, napLai) {
  const kq = the.querySelector(`[data-kntt-kq="${ma}"]`);
  const gia_tri = knttGom(the, true);
  if (!Object.keys(gia_tri).length) {
    toast("Chưa đổi ô nào — nhập giá trị rồi bấm Lưu.", true);
    return;
  }
  try {
    const r = await api(`/ket-noi/dich-vu/${encodeURIComponent(ma)}`, { method: "PUT", body: JSON.stringify({ gia_tri }) });
    if (r.hong.length) {
      const tb = `Lưu được ${r.da_luu.length}, hỏng ${r.hong.length}: ` + r.hong.map((h) => h.loi).join("; ");
      toast(tb, true);
      if (kq) kq.textContent = tb;
      // Ô ĐÃ lưu thì xoá chữ để không trông như chưa lưu; ô hỏng để nguyên cho sửa tiếp.
      r.da_luu.forEach((k) => { const o = the.querySelector(`input[type=password][data-kntt-khoa="${k}"]`); if (o) o.value = ""; });
      if (r.da_luu.length) await napLai();
      return;
    }
    toast(`Đã lưu ${r.da_luu.length} trường — có hiệu lực ngay. Bấm Kiểm tra kết nối để xác nhận.`);
    await napLai();
  } catch (e) { toast(e.message, true); }
}

async function knttKiem(the, ma, napLai) {
  const kq = the.querySelector(`[data-kntt-kq="${ma}"]`);
  if (kq) kq.textContent = "đang kiểm…";
  try {
    const r = await api(`/ket-noi/dich-vu/${encodeURIComponent(ma)}/kiem-tra`, {
      method: "POST", body: JSON.stringify({ gia_tri: knttGom(the, true) }),
    });
    const ghi = r.dung_gia_tri_luu ? "" : " (kiểm bằng giá trị CHƯA LƯU — kết quả không ghi vào trạng thái)";
    const tb = (r.ok ? "✓ " : "✗ ") + r.chi_tiet + ghi;
    if (r.dung_gia_tri_luu) {
      await napLai();
      const kqMoi = document.querySelector(`[data-kntt-kq="${ma}"]`);
      if (kqMoi) kqMoi.textContent = tb;
    } else if (kq) kq.textContent = tb;
  } catch (e) {
    if (kq) kq.textContent = "";
    toast(e.message, true);
  }
}

/* Gắn MỘT lần các bộ nghe sự kiện cho một gốc; `napLai` dựng lại nội dung.
 * Dùng chung với thẻ AI (23-ai-co-ban.js). */
function knttGanSuKien(goc, napLai) {
  if (goc._knttDaGan) return;
  goc._knttDaGan = true;
  goc.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b || !goc.contains(b)) return;
    const the = b.closest("[data-kntt-dv]");
    try {
      if (b.dataset.knhDvMo) {
        // Mở bảng này, đóng bảng khác — không dựng lại để ô đang gõ dở ở
        // bảng khác (nếu có) không mất trước khi người dùng quyết định.
        const ma = b.dataset.knhDvMo;
        knttDvMo = knttDvMo === ma ? null : ma;
        $$("[data-knh-dv-mo]", goc).forEach((n) => {
          const on = n.dataset.knhDvMo === knttDvMo;
          n.setAttribute("aria-expanded", on ? "true" : "false");
          const mo = n.querySelector(".knh-dv__mo");
          if (mo) mo.textContent = on ? "Đóng" : "Mở cấu hình";
          n.closest(".knh-dv")?.classList.toggle("is-mo", on);
          const than = document.getElementById(n.getAttribute("aria-controls"));
          if (than) than.hidden = !on;
        });
        return;
      }
      if (b.hasAttribute("data-kntt-sua-bi-mat") || b.hasAttribute("data-kntt-huy-bi-mat")) {
        const wrap = b.closest("[data-kntt-bi-mat]");
        const sua = b.hasAttribute("data-kntt-sua-bi-mat");
        const input = wrap.querySelector("input");
        wrap.querySelector("[data-kntt-da-luu]").hidden = sua;
        wrap.querySelector("[data-kntt-nhap-bi-mat]").hidden = !sua;
        input.disabled = !sua;
        if (!sua) input.value = "";
        (sua ? input : wrap.querySelector("[data-kntt-sua-bi-mat]")).focus();
        return;
      }
      if (b.dataset.knttLuu) return await knttLuu(the, b.dataset.knttLuu, napLai);
      if (b.dataset.knttLuuEnv) {
        if (!the) return;
        const khoa = b.dataset.knttLuuEnv;
        const o = $$("[data-kntt-khoa]", the).find((el) => el.dataset.knttKhoa === khoa);
        const v = o ? (o.value || "").trim() : "";
        if (!v) {
          toast("Trường này đang trống — nhập giá trị rồi bấm Lưu.", true);
          return;
        }
        b.disabled = true;
        try {
          const r = await api(`/ket-noi/dich-vu/${encodeURIComponent(the.dataset.knttDv)}`, {
            method: "PUT",
            body: JSON.stringify({ gia_tri: { [khoa]: v } }),
          });
          if (r.hong && r.hong.length) {
            const tb = r.hong.map((h) => h.loi).join("; ");
            toast(tb, true);
            const kq = the.querySelector(`[data-kntt-kq="${the.dataset.knttDv}"]`);
            if (kq) kq.textContent = tb;
            return;
          }
          toast("Đã lưu vào Dashboard — có hiệu lực ngay.");
          return await napLai();
        } finally {
          b.disabled = false;
        }
      }
      if (b.dataset.knttKiem) return await knttKiem(the, b.dataset.knttKiem, napLai);
      if (b.dataset.knttXoa) {
        const ok = await hoiHop({
          tieu_de: `Bỏ giá trị ${b.dataset.knttXoa} lưu trên dashboard?`,
          phu: "Hệ thống quay về giá trị trong .env ngay lập tức — nếu .env không có giá trị này, dịch vụ sẽ ở trạng thái Chưa cấu hình cho tới khi nhập lại.",
          nut: "Bỏ, dùng .env", nguy_hiem: true,
        });
        if (!ok) return;
        await api(`/ket-noi/dich-vu/${encodeURIComponent(the.dataset.knttDv)}/${encodeURIComponent(b.dataset.knttXoa)}`, { method: "DELETE" });
        toast("Đã bỏ — đang dùng .env");
        return await napLai();
      }
      if (b.dataset.knttLswh) {
        const o = goc.querySelector(`[data-kntt-lswh-o="${b.dataset.knttLswh}"]`);
        o.innerHTML = knttBangWebhook(await api(`/ket-noi/webhook?dich_vu=${encodeURIComponent(b.dataset.knttLswh)}`));
        return;
      }
      if (b.dataset.knttTaiLai) return await napLai();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function ganKetNoiTichHop(goc) {
  if (!goc) return;
  /* ganKhe() chèn khe gắn SAU .tab__goc, tức cuối tab — ngoài mọi khu vực.
     Chuyển nó vào khu vực "Tích hợp hệ thống ngoài" để knChonPhan ẩn/hiện nó
     như mọi phần khác; phần tử vẫn nằm trong #cc-ket-noi nên sự kiện
     `tab:hien` của khung tab vẫn tới. */
  const khuVuc = $("#kn-phan-tich-hop");
  if (khuVuc) { $("#kn-tich-hop-cho")?.remove(); khuVuc.append(goc); }
  // Lịch sử đọc bằng quyền riêng — không phụ thuộc /ket-noi nạp được hay không.
  knLsKhoiTao();
  const napLai = async () => {
    let d;
    try {
      d = await api("/ket-noi");
    } catch (e) {
      goc.innerHTML = `<p class="empty">Không tải được Tích hợp hệ thống ngoài: ${esc(e.message)}</p>`;
      return;
    }
    state.knttKenh = { theoKenh: Object.fromEntries(d.kenh.map((p) => [p.ma, p])) };
    state.knttTk = Object.fromEntries(d.kenh.flatMap((p) => p.tai_khoan.map((t) => [t.id, t])));
    goc.innerHTML = `<section class="panel knh-th">
      <h2 class="panel__head">Tích hợp hệ thống ngoài
        <span class="panel__note">${d.vault_san_sang ? "bí mật mã hoá trong CSDL, chỉ hiện 4 ký tự cuối"
          : "vault chưa cấu hình — chỉ xem được"}</span></h2>
      <p class="panel__note">Mỗi dịch vụ một bảng riêng — bấm vào dịch vụ cần sửa để mở.
        <b>Kiểm tra kết nối</b> chạy bằng đúng thứ bạn vừa gõ và không lưu gì; <b>Lưu thay đổi</b> có hiệu lực ngay.
        <button type="button" class="btn btn--sm btn--ghost" data-kntt-tai-lai="1">Tải lại</button></p>
      <div class="knh-dv-ds">${d.dich_vu.map((dv) => knttTheDichVu(dv)).join("")}</div>
    </section>`;
    knVe($("#kn-kenh-cu"), knttKenhCu(d.kenh.filter((p) => p.ke_thua && p.tai_khoan.length)));
    // Dòng tài khoản ở khu vực Kênh nhận thêm khả năng nền tảng và webhook.
    if (coQuyen("kenh.doc")) loadKetNoi().catch((e) => console.warn("Không vẽ lại được danh sách kênh:", e));
  };
  knttGanSuKien(goc, napLai);
  await napLai();
}

window.GAN_TAB["cc-ket-noi"] = (el) => ganKetNoiTichHop(el);
/* ---------------- Kết nối & Tích hợp: lịch sử ----------------
 *
 * Khu vực "Lịch sử" của tab, hai bảng:
 *
 *   · Dòng thời gian MỘT tài khoản kênh (UX-08-09): trạng thái kết nối
 *     (account_health_events), sự kiện hệ thống (events) và đổi cấu hình
 *     (lich_su_ket_noi) trên một trục. Trước đây câu "Zalo này rớt lúc nào,
 *     ai bật lại" phải ghép tay từ ba chỗ, một trong số đó không có màn nào.
 *   · Lịch sử thay đổi cấu hình (UX-08-08), lọc theo dịch vụ và thời gian —
 *     trước nằm ở đáy một trang 2.500px, 30 dòng mới nhất, không lọc được.
 *
 * Lọc ở MÁY CHỦ (agent/ket_noi_tich_hop.py): lọc "GHN tháng trước" trên 30
 * dòng mới nhất ở trình duyệt là trả rỗng trong khi sổ có dữ liệu.
 */

const KN_LS_HD = { dat: "đặt", xoa: "bỏ (về .env)", doi_credential: "đổi thông tin đăng nhập", bat: "bật",
  tat: "tạm ngắt", doi_tuy_chon: "đổi tuỳ chọn", tao: "tạo", xoa_tai_khoan: "xoá tài khoản" };
const KN_LS_DICH_VU = {};
const KN_DTG_LOAI = { suc_khoe: "Kết nối", su_kien: "Sự kiện", cau_hinh: "Cấu hình" };
const knLsTrang = { dich_vu: 0, kenh: 0, dich_vu_seq: 0, kenh_seq: 0, ds_seq: 0, dv_seq: 0, mobTab: "kenh" };
const KN_LS_TRUONG = { API_KEY: "Khoá API", API_SECRET: "Khoá bí mật API", TOKEN: "Token truy cập",
  SHOP_ID: "Mã cửa hàng", URL: "Địa chỉ dịch vụ", BASE_URL: "Địa chỉ dịch vụ", credentials: "Thông tin xác thực",
  tai_khoan: "Tài khoản", trang_thai: "Trạng thái", an_binh_luan_co_sdt: "Ẩn bình luận có số điện thoại",
  LLM_PROVIDER: "Nhà cung cấp AI", MODEL_CHAT: "Model trả lời khách", MODEL_HARD: "Model việc khó",
  MODEL_CHEAP: "Model kiểm sức khoẻ", MA_DOI_TAC: "Mã đối tác", KHO_ID: "Mã kho lấy hàng",
  THONG_BAO_AI: "Công tắc thông báo minh bạch AI", TIN_THONG_BAO_AI: "Nội dung thông báo minh bạch AI" };
function knLsNhanTruong(x, nhanServer = "") {
  const k = String(x || "").trim();
  if (nhanServer && nhanServer.toLowerCase() !== k.toLowerCase()) return nhanServer;
  const chuan = k.toUpperCase().replace(/^(ERPNEXT|NEXTERP|GHN|GHTK|ZALO_OA|META|OPENAI|GEMINI|ANTHROPIC)_/, "");
  return KN_LS_TRUONG[k] || KN_LS_TRUONG[chuan] || "Thiết lập kết nối";
}
function knLsPhanTrang(loai, con) {
  return `<nav class="ls-trang" aria-label="Phân trang ${loai === 'kenh' ? 'tài khoản kênh' : 'dịch vụ'}">
    <button class="btn btn--sm btn--ghost" data-kn-ls-page="${loai}" data-buoc="-1" ${knLsTrang[loai] ? '' : 'disabled'}>Trước</button>
    <span>Trang ${knLsTrang[loai] + 1}</span>
    <button class="btn btn--sm btn--ghost" data-kn-ls-page="${loai}" data-buoc="1" ${con ? '' : 'disabled'}>Sau</button></nav>`;
}

/* Mốc "từ" của bộ lọc "N ngày qua", theo giờ máy người xem. Trống = không lọc. */
function knLsTu(ngay) {
  const n = Number(ngay);
  return n > 0 ? new Date(Date.now() - n * 86400000).toISOString() : "";
}

function knttLichSu(ls) {
  if (!ls.length) return '<p class="empty">Không có thay đổi nào trong khoảng đã chọn.</p>';
  return ls.map((x) => `<div class="row"><span class="row__flag row__flag--auto"></span>
    <span class="row__body"><span class="row__title">${esc(x.sua_boi)} ${esc(KN_LS_HD[x.hanh_dong] || x.hanh_dong)} ${
      esc(knLsNhanTruong(x.truong, x.nhan_truong))}${x.bi_mat ? " (bí mật — không hiển thị giá trị)" : ""}</span>
      <span class="row__sub">${esc(KN_LS_DICH_VU[x.dich_vu] || x.dich_vu)}${x.doi_tuong ? " · " + esc(x.doi_tuong) : ""}</span></span>
    <span class="row__side"><span class="row__time">${esc(knttLuc(x.sua_luc))}</span></span></div>`).join("");
}

async function knLsTai() {
  const o = $("#kn-ls-o"), loc = $("#kn-ls-loc");
  if (!o || !loc) return;
  const seq = ++knLsTrang.dich_vu_seq;
  // Sổ cấu hình là của quản trị (luật số 2, agent/api/ket_noi_tich_hop.py):
  // nói thẳng thiếu quyền, đừng để một bảng trống trông như "chưa ai đổi gì".
  if (!coQuyen("cau_hinh.sua")) {
    o.innerHTML = '<div class="ls-cuon"><p class="empty">Cần quyền sửa cấu hình để xem lịch sử thay đổi cấu hình.</p></div>';
    return;
  }
  const q = new URLSearchParams({ gioi_han: "21", bo_qua: String(knLsTrang.dich_vu * 20), chi_dich_vu: "true" });
  if (loc.elements.dich_vu.value) q.set("dich_vu", loc.elements.dich_vu.value);
  const tu = knLsTu(loc.elements.ngay.value);
  if (tu) q.set("tu", tu);
  try {
    o.innerHTML = '<div class="ls-cuon"><p class="empty">Đang tải…</p></div>';
    const rows = await api(`/ket-noi/lich-su?${q}`);
    if (seq !== knLsTrang.dich_vu_seq) return;
    o.innerHTML = `<div class="ls-cuon">${knttLichSu(rows.slice(0, 20))}</div>` + knLsPhanTrang('dich_vu', rows.length > 20);
  } catch (e) {
    if (seq !== knLsTrang.dich_vu_seq) return;
    o.innerHTML = `<div class="ls-cuon"><p class="empty">Không tải được lịch sử: ${esc(e.message)}</p></div>`;
  }
}

function knDtgDong(x) {
  // Do not render arbitrary technical values (including historical credentials).
  const kt = [];
  return `<li class="knh-dtg__muc knh-dtg__muc--${esc(x.muc)}">
    <span class="knh-cham knh-cham--${esc(x.muc)}" aria-hidden="true"></span>
    <div class="knh-dtg__than">
      <div><span class="knh-dtg__loai">${esc(KN_DTG_LOAI[x.loai] || x.loai)}</span> <b>${esc(x.tieu_de)}</b>${
        x.mo_ta ? ` <span class="knh-dtg__mo-ta">${esc(x.mo_ta)}</span>` : ""}</div>
      <small><time datetime="${esc(x.luc)}">${esc(knttLuc(x.luc))}</time> · ${esc(x.boi || "Hệ thống")}</small>
      ${kt.length ? `<details class="knh-nangcao"><summary>Chi tiết kỹ thuật</summary>
        <dl class="knh-dl">${kt.map(([k, v]) => `<dt>${esc(k)}</dt><dd><code>${esc(v)}</code></dd>`).join("")}</dl></details>` : ""}
    </div></li>`;
}

async function knDtgTai() {
  const o = $("#kn-dtg-o"), loc = $("#kn-dtg-loc");
  if (!o || !loc) return;
  const seq = ++knLsTrang.kenh_seq;
  const id = loc.elements.account_id.value;
  if (!id) { o.innerHTML = '<div class="ls-cuon"><p class="empty">Chọn một tài khoản để xem dòng thời gian.</p></div>'; return; }
  const q = new URLSearchParams({ gioi_han: "21", bo_qua: String(knLsTrang.kenh * 20) });
  if (loc.elements.loai.value) q.set("loai", loc.elements.loai.value);
  const tu = knLsTu(loc.elements.ngay.value);
  if (tu) q.set("tu", tu);
  o.innerHTML = '<div class="ls-cuon"><p class="empty">Đang tải…</p></div>';
  try {
    const d = await api(`/ket-noi/kenh/${encodeURIComponent(id)}/dong-thoi-gian?${q}`);
    if (seq !== knLsTrang.kenh_seq) return;
    const noiDung = d.su_kien.length
      ? `<p class="hint ls-cuon__ten">${esc(d.display_name)}</p><ol class="knh-dtg">${d.su_kien.slice(0, 20).map(knDtgDong).join("")}</ol>`
      : '<p class="empty">Không có sự kiện nào trong khoảng đã chọn — thử mở rộng thời gian.</p>';
    o.innerHTML = `<div class="ls-cuon">${noiDung}</div>` + knLsPhanTrang('kenh', d.su_kien.length > 20);
  } catch (e) {
    if (seq !== knLsTrang.kenh_seq) return;
    o.innerHTML = `<div class="ls-cuon"><p class="empty">Không tải được dòng thời gian: ${esc(e.message)}</p></div>`;
  }
}

/* Danh sách tài khoản cho ô chọn — lấy theo phạm vi kênh của người xem. */
async function knDtgDanhSach() {
  const chon = $("#kn-dtg-tk");
  if (!chon) return;
  const seq = ++knLsTrang.ds_seq;
  if (!coQuyen("kenh.doc")) { chon.innerHTML = '<option value="">Không có quyền xem tài khoản</option>'; return; }
  try {
    const ds = await api("/channel-accounts");
    if (seq !== knLsTrang.ds_seq) return;
    const cu = chon.value;
    chon.innerHTML = (ds.length ? '' : '<option value="">Chưa có tài khoản trong phạm vi của bạn</option>') + ds.map((a) =>
      `<option value="${esc(a.id)}">${esc(a.display_name)} · ${esc(CHANNEL_LABEL[a.channel] || a.channel)}</option>`).join("");
    chon.value = ds.some((a) => String(a.id) === cu) ? cu : String(ds[0]?.id || '');
    if (chon.value !== cu) { knLsTrang.kenh = 0; ++knLsTrang.kenh_seq; }
  } catch (e) {
    if (seq !== knLsTrang.ds_seq) return;
    chon.innerHTML = '<option value="">Không tải được tài khoản</option>';
    toast(e.message, true);
  }
}

async function knLsDanhMuc() {
  const dv = $("#kn-ls-dv");
  if (!dv) return;
  const seq = ++knLsTrang.dv_seq;
  dv.disabled = !coQuyen("cau_hinh.sua");
  if (dv.disabled) { dv.innerHTML = '<option value="">Tất cả dịch vụ</option>'; return; }
  try {
    const ds = await api('/ket-noi/lich-su/dich-vu');
    if (seq !== knLsTrang.dv_seq) return;
    const cu = dv.value;
    ds.forEach(d => { KN_LS_DICH_VU[d.ma] = d.ten; });
    dv.innerHTML = '<option value="">Tất cả dịch vụ</option>' + ds.map(d =>
      `<option value="${esc(d.ma)}">${esc(d.ten)}</option>`).join('');
    dv.value = ds.some(d => d.ma === cu) ? cu : '';
    if (cu !== dv.value) knLsTrang.dich_vu = 0;
  } catch (e) {
    if (seq !== knLsTrang.dv_seq) return;
    toast(`Không tải được danh mục dịch vụ: ${e.message}`, true);
  }
}

function knLsQuyen() {
  const loai = $("#kn-dtg-loc")?.elements.loai;
  if (!loai) return;
  const option = loai.querySelector('[value="cau_hinh"]');
  if (coQuyen('cau_hinh.sua')) {
    if (!option) loai.add(new Option('Thay đổi cấu hình', 'cau_hinh'));
  } else {
    if (loai.value === 'cau_hinh') { loai.value = ''; knLsTrang.kenh = 0; }
    option?.remove();
  }
}

/* Mở khu vực Lịch sử: nạp lại cả hai bảng. Chỉ khi đã đăng nhập — hàm có thể
 * được gọi lúc khôi phục khu vực đã nhớ, trước khi phiên kịp kiểm. */
async function knLsMo() {
  if (!state.toiQuyen || !$("#kn-ls-o")?._knGan) return;
  knLsQuyen();
  await Promise.all([knDtgDanhSach(), knLsDanhMuc()]);
  await Promise.all([knLsTai(), knDtgTai()]);
}

function knChonLsTab(tab) {
  const goc = $("#kn-phan-lich-su");
  knLsTrang.mobTab = tab === "dich_vu" ? "dich_vu" : "kenh";
  if (!goc) return;
  goc.dataset.lsTab = knLsTrang.mobTab;
  $$("[data-kn-ls-tab]", goc).forEach((b) => {
    const on = b.dataset.knLsTab === knLsTrang.mobTab;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
}

/* Nút "Dòng thời gian" trên dòng tài khoản: sang khu vực Lịch sử, chọn sẵn. */
async function knMoDongThoiGian(id) {
  knLsTrang.kenh = 0;
  knChonLsTab("kenh");
  knChonPhan("lich-su");
  await knDtgDanhSach();
  const chon = $("#kn-dtg-tk");
  if (chon && Array.from(chon.options).some(o => o.value === String(id))) chon.value = id;
  await knDtgTai();
  $("#kn-dtg-panel")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

/* Gắn MỘT lần, khi mô-đun tab được gắn (22-ket-noi-tich-hop.js). */
function knLsKhoiTao() {
  const o = $("#kn-ls-o");
  if (!o || o._knGan) return;
  o._knGan = true;
  knChonLsTab(knLsTrang.mobTab);
  knLsQuyen();
  $("#kn-ls-loc")?.addEventListener("change", () => { knLsTrang.dich_vu = 0; knLsTai(); });
  $("#kn-dtg-loc")?.addEventListener("change", () => { knLsTrang.kenh = 0; knDtgTai(); });
  $("#kn-phan-lich-su")?.addEventListener("click", e => {
    const tabBtn = e.target.closest("[data-kn-ls-tab]");
    if (tabBtn) {
      knChonLsTab(tabBtn.dataset.knLsTab);
      return;
    }
    const b = e.target.closest('[data-kn-ls-page]');
    if (!b || b.disabled) return;
    const loai = b.dataset.knLsPage;
    knLsTrang[loai] = Math.max(0, knLsTrang[loai] + Number(b.dataset.buoc));
    if (loai === 'kenh') knDtgTai(); else knLsTai();
  });
  // Ô chọn là bộ lọc, không có nút gửi: chặn Enter khỏi tải lại trang.
  $$("#kn-ls-loc, #kn-dtg-loc").forEach((f) => f.addEventListener("submit", (e) => e.preventDefault()));
  if (state.knPhan === "lich-su") knLsMo();
}
/* ---------------- Cấu hình AI cơ bản: nhà cung cấp, khoá, model, thông báo AI ----------------
 *
 * Gắn qua `GAN_TAB['ai-co-ban-nha-cung-cap']`. Dùng chung bộ Lưu / Kiểm tra
 * / Bỏ-về-.env của 22-ket-noi-tich-hop.js (`knttGanSuKien`): thẻ AI chỉ là
 * một dịch vụ nữa (`ai`) với cách vẽ ô riêng.
 *
 * Công tắc bật/tắt AI và chế độ Gợi ý/Tự động KHÔNG ở đây — chúng thuộc
 * khung "Cấu hình cơ bản" của màn AI Agent.
 */

function aiTruong(d, khoa) {
  return d.the.truong.find((m) => m.khoa === khoa) || { khoa, nhan: khoa, hien: "", nguon: "trong" };
}

function aiChonModel(d, m) {
  const co = Object.values(d.model_theo_ho).some((ds) => ds.includes(m.hien));
  const nhom = Object.entries(d.model_theo_ho).map(([ho, ds]) =>
    `<optgroup label="${esc({ gemini: "Gemini", claude: "Claude", gpt: "OpenAI GPT" }[ho] || ho)}">${
      ds.map((x) => `<option value="${esc(x)}"${x === m.hien ? " selected" : ""}>${esc(x)}</option>`).join("")}</optgroup>`).join("");
  return `<label class="field"><span>${esc(m.nhan)} <em class="hint">${esc(d.model_dung_cho[m.khoa] || "")}</em></span>
    <select data-kntt-khoa="${esc(m.khoa)}">${co ? "" : `<option value="${esc(m.hien)}" selected>${esc(m.hien || "—")}</option>`}${nhom}</select></label>
    ${knttDongNguon(m)}`;
}

/* Chỉ hiện ô khoá/endpoint của nhà cung cấp ĐANG CHỌN. Hiện cả ba là mời
 * người ta dán khoá Anthropic khi đang chạy Gemini: lưu đúng, kiểm đúng,
 * agent vẫn im — không có gì nổ để mà biết nhìn đâu. Ô bị ẩn được xoá chữ
 * để khoá cũ không lén đi theo lần Lưu sau. */
function aiHienTheoNhaCungCap(the, d) {
  const sel = the.querySelector('[data-kntt-khoa="LLM_PROVIDER"]');
  if (!sel) return;
  const ncc = d.nha_cung_cap.find((n) => n.ma === sel.value) || {};
  $$("[data-ai-khoa-cua]", the).forEach((dong) => {
    const an = dong.dataset.aiKhoaCua !== ncc.khoa && !(dong.dataset.aiKhoaCua === "OPENAI_BASE_URL" && ncc.endpoint);
    dong.hidden = an;
    if (an) $$("input[type=password]", dong).forEach((o) => { o.value = ""; });
  });
  const note = the.querySelector("[data-ai-ghichu]");
  if (note) note.textContent = ncc.ghi_chu || "";
}

function aiTheNhaCungCap(d) {
  const p = aiTruong(d, "LLM_PROVIDER");
  const the = d.the;
  const chon = `<label class="field"><span>Nhà cung cấp</span><select data-kntt-khoa="LLM_PROVIDER">${
    d.nha_cung_cap.map((n) => `<option value="${esc(n.ma)}"${n.ma === p.hien ? " selected" : ""}${
      n.ho_tro ? "" : " disabled"}>${esc(n.ten)}${n.ho_tro ? "" : " (chưa hỗ trợ)"}</option>`).join("")}</select></label>
    ${knttDongNguon(p)}
    <p class="row__sub" data-ai-ghichu></p>`;
  const khoa = ["GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL"].map((k) =>
    `<div data-ai-khoa-cua="${k}">${knttO(aiTruong(d, k))}</div>`).join("");
  const canh = d.canh_bao.length
    ? `<div class="kntt-canhbao">${d.canh_bao.map((c) => `<p class="row__sub"><b>⚠ ${esc(c)}</b></p>`).join("")}</div>` : "";
  return `<section class="kntt-the" data-kntt-dv="ai">
    <h3 class="kntt-the__dau">${knttCham(the.trang_thai, the.nhan_trang_thai)} <b>Nhà cung cấp AI</b>
      <span class="tag tag--${{ thanh_cong: "auto", loi: "halt", chua_kiem_tra: "assist" }[the.trang_thai] || "plain"}">${
        esc(the.nhan_trang_thai)}</span></h3>
    ${the.thieu.length ? `<p class="row__sub"><b>Còn thiếu:</b> ${the.thieu.map(esc).join(", ")}</p>` : ""}
    ${canh}
    <div class="kntt-truong">${chon}${khoa}
      ${["MODEL_CHAT", "MODEL_HARD", "MODEL_CHEAP"].map((k) => aiChonModel(d, aiTruong(d, k))).join("")}</div>
    <div class="rowbtns">
      <button type="button" class="btn btn--sm" data-kntt-kiem="ai">Kiểm tra kết nối</button>
      <button type="button" class="btn btn--sm btn--go" data-kntt-luu="ai">Lưu</button>
      <span class="row__sub" data-kntt-kq="ai" aria-live="polite"></span>
    </div>
    ${knttKetQuaKiem(the.kiem)}
    <p class="row__sub">Đổi nhà cung cấp, khoá hay model có hiệu lực từ tin nhắn kế tiếp, không cần khởi động lại.</p>
  </section>`;
}

function aiTheThongBao(d) {
  const tb = d.thong_bao_ai;
  const bat = tb.the.truong.find((m) => m.khoa === "THONG_BAO_AI") || { hien: "bat" };
  const nd = tb.the.truong.find((m) => m.khoa === "TIN_THONG_BAO_AI") || { hien: tb.mac_dinh, nguon: "env" };
  return `<section class="kntt-the" data-kntt-dv="thong_bao_ai">
    <h3 class="kntt-the__dau"><b>Thông báo minh bạch AI</b>
      <span class="tag ${bat.hien === "tat" ? "tag--halt" : "tag--auto"}">${bat.hien === "tat" ? "Đang tắt" : "Đang bật"}</span></h3>
    <p class="row__sub">Báo khách đang nói với trợ lý AI và cách gặp nhân viên (NĐ 356/2025). ${esc(tb.chong_lap)}</p>
    <label class="field"><span>Gửi thông báo</span><select data-kntt-khoa="THONG_BAO_AI">
      <option value="bat"${bat.hien !== "tat" ? " selected" : ""}>Bật</option>
      <option value="tat"${bat.hien === "tat" ? " selected" : ""}>Tắt (bảng kiểm sẵn sàng sẽ cảnh báo)</option></select></label>
    <label class="field"><span>Nội dung <em class="hint">{ten} = tên thương hiệu. Phải có chữ "AI", một cụm gọi người
      trong ngoặc kép mà hệ thống nhận ra (vd "gặp nhân viên"), và nhắc dữ liệu da là nhạy cảm.</em></span>
      <textarea rows="4" maxlength="600" data-kntt-khoa="TIN_THONG_BAO_AI">${esc(nd.hien)}</textarea></label>
    <p class="row__sub">Khách sẽ đọc: “${esc(tb.xem_truoc)}”</p>
    <div class="rowbtns">
      <button type="button" class="btn btn--sm btn--go" data-kntt-luu="thong_bao_ai">Lưu</button>
      ${nd.nguon === "csdl" ? '<button type="button" class="btn btn--sm btn--ghost" data-kntt-xoa="TIN_THONG_BAO_AI">Về câu mặc định</button>' : ""}
      <span class="row__sub" data-kntt-kq="thong_bao_ai" aria-live="polite"></span>
    </div>
  </section>`;
}

async function ganAiCoBan(goc) {
  if (!goc) return;
  let duLieu = null;
  const napLai = async () => {
    try {
      duLieu = await api("/ket-noi/ai");
    } catch (e) {
      goc.innerHTML = `<p class="empty">Không tải được cấu hình AI: ${esc(e.message)}</p>`;
      return;
    }
    /* Bọc trong `.panel` như mọi khối khác của màn (UX-17-04): trước đây
       tiêu đề và hai thẻ nằm trơ trên nền trang, trông như một màn khác. */
    goc.innerHTML = `<section class="panel ai-ncc">
      <h2 class="panel__head">Nhà cung cấp và model
        <span class="panel__note">${duLieu.vault_san_sang ? "khoá mã hoá trong CSDL, chỉ hiện 4 ký tự cuối"
          : "vault chưa cấu hình — chỉ xem được"}</span></h2>
      ${aiTheNhaCungCap(duLieu)}
      ${aiTheThongBao(duLieu)}
    </section>`;
    aiHienTheoNhaCungCap(goc.querySelector('[data-kntt-dv="ai"]'), duLieu);
  };
  knttGanSuKien(goc, napLai);
  goc.addEventListener("change", (e) => {
    if (e.target.closest('[data-kntt-khoa="LLM_PROVIDER"]') && duLieu) {
      aiHienTheoNhaCungCap(goc.querySelector('[data-kntt-dv="ai"]'), duLieu);
    }
  });
  await napLai();
}

window.GAN_TAB["ai-co-ban-nha-cung-cap"] = (el) => ganAiCoBan(el);
/* ================= NHÂN SỰ & PHÂN QUYỀN (phiếu việc mục 12–13) =================
 *
 * Bốn tab gắn vào khung tab của dashboard (UX-13-08 — trước đây danh sách
 * người, lịch ca, lịch sử và vai trò dồn trên hai trang dài):
 *
 *   GAN_TAB["ns-nhan-vien"]  24b — tài khoản: tìm, lọc, xem chi tiết, sửa,
 *                            đặt lại mật khẩu, khoá kèm chuyển việc
 *   GAN_TAB["ns-vai-tro"]    24c — vai trò và bảng cấp quyền
 *   GAN_TAB["ns-lich-su"]    24c — lịch sử nhân sự & phân quyền
 *   tab "ns-lich-ca"         lịch ca (16-lich-ca.js, nội dung sẵn trong HTML)
 *
 * Tệp này giữ phần DÙNG CHUNG: dữ liệu, bảng tick quyền, khung xem quyền một
 * người, ngăn kéo chi tiết, lịch sử, khoá / mở khoá / chuyển việc / đặt lại
 * mật khẩu. Màn "Nhân sự" cũ (09-nhan-su.js) cũng gọi các hàm ở đây: hai bản
 * chép của một luật là hai chỗ để luật ấy lệch nhau.
 *
 * MỌI NÚT Ở ĐÂY ĐỀU CÓ CHỐT Ở MÁY CHỦ. Ẩn nút theo quyền chỉ để màn hình
 * không mời một 403 mỗi lần bấm — không phải để bảo vệ gì.
 */
window.GAN_TAB = window.GAN_TAB || {};

const nsv = { nguoi: [], vaiTro: [], nhom: [], nhayCam: {}, xemQuyen: null };

function nsvCo(quyen) {
  return !!(state.toiQuyen && state.toiQuyen.has(quyen));
}

async function nsvTaiDuLieu() {
  const [nd, vt, dm] = await Promise.all([
    api("/nguoi-dung"), api("/vai-tro"), api("/quyen"),
  ]);
  nsv.nguoi = nd.nguoi_dung || [];
  nsv.vaiTro = vt.vai_tro || [];
  nsv.nhom = dm.nhom_hien_thi || [];
  nsv.nhayCam = dm.nhay_cam || {};
}

/* Nhãn tiếng Việt của một mã quyền — lịch sử lưu MÃ (bền qua các lần đổi
   nhãn), màn hình hiện NHÃN (người đọc không thuộc mã). */
function nsvNhanQuyen(ma) {
  for (const g of nsv.nhom) {
    const q = g.quyen.find((x) => x.ma === ma);
    if (q) return q.nhan;
  }
  return ma;
}

function nsvNgay(iso) {
  return iso ? new Date(iso).toLocaleString("vi-VN", {
    day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
  }) : "—";
}

/* Bỏ dấu để tìm: người gõ "xoa" phải thấy "Xoá vĩnh viễn…". Gõ tiếng Việt có
   dấu trên điện thoại chậm, và một ô tìm bắt gõ đúng dấu là ô tìm hỏng. */
function nsvBoDau(s) {
  return String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "")
    .replace(/đ/g, "d").replace(/Đ/g, "d").toLowerCase();
}

/* ---------------- quyền nhạy cảm (danh sách ở máy chủ: QUYEN_NHAY_CAM) ---------------- */

function nsvLaNhayCam(ma) {
  return Object.prototype.hasOwnProperty.call(nsv.nhayCam, ma);
}

function nsvTheNhayCam(ma) {
  return nsvLaNhayCam(ma)
    ? `<span class="pill pill--halt" title="${esc(nsv.nhayCam[ma])}">nhạy cảm</span>` : "";
}

function nsvTatCaMa() {
  return nsv.nhom.flatMap((g) => g.quyen.map((q) => q.ma));
}

/* Quyền một vai trò THẬT SỰ cấp. Ngừng dùng thì không cấp gì — cùng luật với
   `doc_phien` ở máy chủ; tính khác là màn hình nói một người có quyền mà
   thật ra không có. */
function nsvQuyenCuaVai(v) {
  if (!v || v.dang_dung === false) return [];
  return v.toan_quyen ? nsvTatCaMa() : (v.quyen || []);
}

function nsvVaiCuaNguoi(n) {
  return (n.vai_tro_id || []).map((id) => nsv.vaiTro.find((v) => v.id === id)).filter(Boolean);
}

/* Vai trò đang dùng của một người -> quyền nhạy cảm nó cấp. Cùng hình với
   `vai_tro_nhay_cam_cua` ở máy chủ (SEC-13-01). */
function nsvVaiNhayCam(n) {
  const ra = {};
  for (const v of nsvVaiCuaNguoi(n)) {
    const nc = nsvQuyenCuaVai(v).filter(nsvLaNhayCam);
    if (nc.length) ra[v.ten] = nc;
  }
  return ra;
}

/* Quyền người này có mà NGƯỜI ĐANG THAO TÁC không có. Khác rỗng thì máy chủ
   sẽ từ chối sửa/khoá/đặt lại mật khẩu (`chan_cap_vuot`) — khoá nút trước,
   kèm lý do, thay vì để người ta bấm rồi đọc 403. */
function nsvVuotQuyen(n) {
  if (!state.toiQuyen) return [];
  const co = new Set(nsvVaiCuaNguoi(n).flatMap(nsvQuyenCuaVai));
  return [...co].filter((q) => !state.toiQuyen.has(q));
}

/* ---------------- dùng chung: bảng tick quyền theo nhóm (UX-12-03) ---------------- */

/* Nhóm theo CHỨC NĂNG dashboard (máy chủ trả `nhom_hien_thi`, đúng thứ tự
 * phiếu việc), không theo tiền tố mã. Mỗi nhóm THU GỌN được và nói sẵn
 * "đã chọn 3/5" — 46 ô tick phẳng là thứ người ta tick theo linh cảm.
 *
 * Mã quyền (`khach.xoa`) chỉ còn trong `title`: người quản trị đọc nhãn;
 * mã chỉ cần khi đối chiếu thông báo 403 ("Thiếu quyền: khach.xoa"), và rê
 * chuột / ô tìm (tìm được cả theo mã) là đủ cho việc đó.
 *
 * `khoa` = chỉ xem (vai trò Quản trị lấy quyền từ mã, tick ở đó vô tác dụng). */
function nsvBangQuyen(dangCo, khoa = false) {
  const co = new Set(dangCo || []);
  if (!nsv.nhom.length) return '<p class="empty">Chưa tải được danh mục quyền.</p>';
  const tong = nsv.nhom.reduce((n, g) => n + g.quyen.length, 0);
  const nhom = nsv.nhom.map((g) => {
    const chon = g.quyen.filter((q) => co.has(q.ma)).length;
    const nc = g.quyen.filter((q) => nsvLaNhayCam(q.ma)).length;
    return `<details class="quyen__nhom nsv-nhom" data-nsv-nhom="${esc(g.ma)}">
      <summary><span class="nsv-nhom__ten">${esc(g.ten)}</span>
        <span class="nsv-nhom__dem" data-nsv-dem-nhom>${chon}/${g.quyen.length}</span>
        ${nc ? `<span class="pill pill--halt">${nc} nhạy cảm</span>` : ""}
        ${khoa ? "" : `<button type="button" class="btn btn--sm btn--ghost nsv-nhom__ca"
          data-nsv-ca-nhom="${esc(g.ma)}">chọn / bỏ cả nhóm</button>`}</summary>
      ${g.quyen.map((q) => `<label class="quyen__o${nsvLaNhayCam(q.ma) ? " is-nhay-cam" : ""}"
          title="Mã: ${esc(q.ma)}" data-nsv-tim="${esc(nsvBoDau(`${q.nhan} ${q.ma} ${g.ten}`))}">
        <input type="checkbox" name="quyen" value="${esc(q.ma)}"${co.has(q.ma) ? " checked" : ""}${khoa ? " disabled" : ""}>
        <span>${esc(q.nhan)}</span>${nsvTheNhayCam(q.ma)}</label>`).join("")}
    </details>`;
  }).join("");
  return `<div class="nsv-mt" data-nsv-ma-tran>
    <div class="nsv-mt__cong-cu">
      <input type="search" class="nsv-tim" data-nsv-tim-quyen autocomplete="off"
             placeholder="Tìm quyền: xoá, cấu hình, khach.pii…" aria-label="Tìm quyền">
      <button type="button" class="btn btn--sm btn--ghost" data-nsv-mo-nhom="1">Mở hết</button>
      <button type="button" class="btn btn--sm btn--ghost" data-nsv-mo-nhom="0">Thu gọn</button>
      <span class="nsv-mt__dem" data-nsv-dem-chon>${co.size}/${tong} quyền</span>
    </div>
    ${nhom}
    <p class="empty" data-nsv-khong-thay hidden>Không có quyền nào khớp.</p>
  </div>`;
}

function nsvDemLai(mt) {
  if (!mt) return;
  $$("[data-nsv-nhom]", mt).forEach((g) => {
    const o = $$('input[name="quyen"]', g);
    const d = g.querySelector("[data-nsv-dem-nhom]");
    if (d) d.textContent = `${o.filter((i) => i.checked).length}/${o.length}`;
  });
  const tong = $$('input[name="quyen"]', mt);
  const d = mt.querySelector("[data-nsv-dem-chon]");
  if (d) d.textContent = `${tong.filter((i) => i.checked).length}/${tong.length} quyền`;
}

function nsvLocQuyen(mt, chu) {
  const k = nsvBoDau(chu).trim();
  let thay = 0;
  $$("[data-nsv-nhom]", mt).forEach((g) => {
    let co = 0;
    $$("[data-nsv-tim]", g).forEach((o) => {
      const hop = !k || o.dataset.nsvTim.includes(k);
      o.hidden = !hop;
      if (hop) co += 1;
    });
    g.hidden = !co;
    if (k) g.open = co > 0;
    thay += co;
  });
  const kt = mt.querySelector("[data-nsv-khong-thay]");
  if (kt) kt.hidden = thay > 0;
}

/* Lắng nghe ở `document`: bảng tick vẽ ở cả màn cũ (#nsQuyen) lẫn ngăn kéo
   của tab Vai trò — một bộ bắt cho mọi chỗ, không gắn lại mỗi lần vẽ. */
document.addEventListener("click", (e) => {
  const ca = e.target.closest("[data-nsv-ca-nhom]");
  if (ca) {
    e.preventDefault();                       // nút nằm trong <summary>: đừng gập nhóm
    const o = $$('input[name="quyen"]:not(:disabled)', ca.closest("[data-nsv-nhom]"));
    const batHet = o.some((i) => !i.checked);
    o.forEach((i) => { i.checked = batHet; });
    nsvDemLai(ca.closest("[data-nsv-ma-tran]"));
    return;
  }
  const mo = e.target.closest("[data-nsv-mo-nhom]");
  if (mo) {
    $$("[data-nsv-nhom]", mo.closest("[data-nsv-ma-tran]"))
      .forEach((g) => { g.open = mo.dataset.nsvMoNhom === "1"; });
  }
});
document.addEventListener("input", (e) => {
  if (e.target.matches("[data-nsv-tim-quyen]")) {
    nsvLocQuyen(e.target.closest("[data-nsv-ma-tran]"), e.target.value);
  }
});
document.addEventListener("change", (e) => {
  if (e.target.name === "quyen") nsvDemLai(e.target.closest("[data-nsv-ma-tran]"));
  if (e.target.matches("[data-nsv-hien-ca]") && nsv.xemQuyen) {
    const khung = e.target.closest("[data-nsv-xem-quyen]");
    if (khung) khung.outerHTML = nsvVeQuyenNguoi(nsv.xemQuyen, e.target.checked);
  }
});

/* ---------------- dùng chung: quyền THỰC TẾ của một người (UX-13-02, MD-UX-13-04) ---------------- */

/* Tóm tắt theo nhóm ("Hội thoại 3/5"), mở từng nhóm để xem chi tiết và vai
 * trò nào cấp. "Hiển thị cả quyền chưa cấp" để đối chiếu — câu hỏi người ta
 * mang tới màn này thường là "vì sao người này KHÔNG vào được màn X". */
function nsvVeQuyenNguoi(d, hienCa = false) {
  nsv.xemQuyen = d;
  const co = d.quyen || {};
  const tong = Object.keys(co).length;
  const nhom = nsv.nhom.map((g) => {
    const coNhom = g.quyen.filter((q) => co[q.ma]);
    const dong = hienCa ? g.quyen : coNhom;
    if (!dong.length) return "";
    const nc = coNhom.filter((q) => nsvLaNhayCam(q.ma)).length;
    return `<details class="quyen__nhom nsv-nhom">
      <summary><span class="nsv-nhom__ten">${esc(g.ten)}</span>
        <span class="nsv-nhom__dem">${coNhom.length}/${g.quyen.length}</span>
        ${nc ? `<span class="pill pill--halt">${nc} nhạy cảm</span>` : ""}</summary>
      ${dong.map((q) => co[q.ma]
        ? `<div class="quyen__o" title="Mã: ${esc(q.ma)}"><span class="nsv-ky nsv-ky--co">✓</span>
            <span>${esc(q.nhan)}</span>${nsvTheNhayCam(q.ma)}<small>${esc(co[q.ma].join(", "))}</small></div>`
        : `<div class="quyen__o is-chua" title="Mã: ${esc(q.ma)}"><span class="nsv-ky">–</span>
            <span>${esc(q.nhan)}</span><small>chưa cấp</small></div>`).join("")}
    </details>`;
  }).join("");
  return `<div class="nsv-xq" data-nsv-xem-quyen>
    <div class="nsv-xq__dau">
      <span><b>${tong}</b> quyền hiệu lực${(d.vai_tro || []).length ? ` · từ ${esc(d.vai_tro.join(", "))}` : ""}</span>
      <label class="nsv-bat"><input type="checkbox" data-nsv-hien-ca${hienCa ? " checked" : ""}>
        Hiển thị cả quyền chưa cấp</label>
    </div>
    ${nhom || '<p class="empty">Chưa được cấp quyền nào. Người này đăng nhập được nhưng mọi màn đều trống.</p>'}
    ${(d.vai_tro_ngung || []).length ? `<p class="panel__note">Vai trò đã ngừng dùng (không cấp gì): ${esc(d.vai_tro_ngung.join(", "))}</p>` : ""}
  </div>`;
}

/* ---------------- dùng chung: ngăn kéo chi tiết (UX-13-01) ---------------- */

/* Sửa người, sửa vai trò, xem chi tiết mở trong NGĂN KÉO bên phải thay vì
 * chèn form vào giữa danh sách: chèn giữa danh sách là cả trang nhảy, và
 * form dài đẩy danh sách đi mất — người ta sửa mà không còn thấy mình đang
 * sửa ai. Ngăn kéo nằm TRONG tab (bộ bắt sự kiện của tab bắt được nút
 * trong nó), `position: fixed` nên vẫn phủ cả màn hình. */
function nsvKhungNgan() {
  return `<div class="nsv-ngan" data-nsv-ngan hidden role="dialog" aria-modal="true">
    <div class="nsv-ngan__nen" data-nsv-ngan-dong></div>
    <aside class="nsv-ngan__than">
      <header class="nsv-ngan__dau"><h2 data-nsv-ngan-ten></h2>
        <button type="button" class="btn btn--sm btn--ghost" data-nsv-ngan-dong aria-label="Đóng">Đóng</button></header>
      <div class="nsv-ngan__noi" data-nsv-ngan-noi></div>
    </aside>
  </div>`;
}

function nsvMoNgan(el, tieuDe, html) {
  const n = el.querySelector("[data-nsv-ngan]");
  n.querySelector("[data-nsv-ngan-ten]").textContent = tieuDe;
  n.querySelector("[data-nsv-ngan-noi]").innerHTML = html;
  n.hidden = false;
  document.body.classList.add("is-ngan-mo");
  setTimeout(() => {
    const dau = n.querySelector("[data-nsv-ngan-noi] input:not([disabled]), [data-nsv-ngan-noi] select");
    (dau || n.querySelector("[data-nsv-ngan-dong].btn")).focus();
  }, 0);
}

function nsvDongNgan(n) {
  if (!n || n.hidden) return;
  n.hidden = true;
  n.querySelector("[data-nsv-ngan-noi]").innerHTML = "";
  if (!$$("[data-nsv-ngan]").some((x) => !x.hidden)) document.body.classList.remove("is-ngan-mo");
}

document.addEventListener("click", (e) => {
  const d = e.target.closest("[data-nsv-ngan-dong]");
  if (d) nsvDongNgan(d.closest("[data-nsv-ngan]"));
});
// Bắt ở pha CAPTURE: hộp hỏi (hoiHop) đang mở thì Esc là của nó — chạy sau
// nó là Esc đóng cả hộp lẫn ngăn kéo, mất form đang sửa dở.
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || hoiDangMo) return;
  $$("[data-nsv-ngan]").filter((x) => !x.hidden).forEach(nsvDongNgan);
}, true);

/* ---------------- dùng chung: lịch sử ---------------- */

function nsvPill(ds, dau, lop) {
  return (ds || []).map((x) =>
    `<span class="pill${lop ? " " + lop : ""}">${dau} ${esc(nsvNhanQuyen(x))}</span>`).join(" ");
}

function nsvTomTatLichSu(d) {
  const ct = d.chi_tiet || {};
  const truoc = ct.truoc || {};
  const sau = ct.sau || {};
  let them = "";
  if (d.loai === "nguoi_dung.vai_tro") {
    // Vai trò thêm/bớt, rồi QUYỀN HIỆU LỰC được/mất — vai trò khác cũng cấp
    // thì không tính là mất (mục 13.6).
    them = [nsvPill(ct.them, "+ vai trò", ""), nsvPill(ct.bot, "− vai trò", "pill--warn"),
            nsvPill(ct.quyen_them, "+", ""), nsvPill(ct.quyen_bot, "−", "pill--warn")]
      .filter(Boolean).join(" ");
  } else if (d.loai === "auth.tao_nguoi_dung") {
    const vai = Array.isArray(sau.vai_tro) ? sau.vai_tro : (Array.isArray(ct.them) ? ct.them : []);
    them = '<span class="pill">Đã tạo tài khoản nhân viên</span>'
      + (vai.length ? ` <span class="pill">Vai trò: ${esc(vai.join(", "))}</span>` : "")
      + (sau.phai_doi_mat_khau ? ' <span class="pill">phải đổi mật khẩu lần đầu</span>' : "");
  } else if (d.loai === "nguoi_dung.sua") {
    them = ["ho_ten", "email"].filter((k) => truoc[k] !== sau[k]).map((k) =>
      k === "email" ? '<span class="pill">Đã cập nhật email</span>' :
        `<span class="pill">Họ tên: ${esc(truoc[k] || "—")} → ${esc(sau[k] || "—")}</span>`).join(" ");
  } else if (d.loai === "auth.khoa_nguoi_dung") {
    them = `<span class="pill${sau.khoa ? " pill--warn" : ""}">${sau.khoa ? "Khoá" : "Mở khoá"}</span>`
      + (ct.de_lai_viec ? ` <span class="pill pill--warn">để lại ${ct.de_lai_viec.so_hoi_thoai} hội thoại, ${ct.de_lai_viec.so_cong_viec} việc</span>` : "")
      + (ct.vai_tro_nhay_cam ? ` <span class="pill pill--halt">mở kèm quyền nhạy cảm: ${esc(Object.keys(ct.vai_tro_nhay_cam).join(", "))}</span>` : "");
  } else if (d.loai === "nguoi_dung.chuyen_viec") {
    them = `<span class="pill">${ct.so_hoi_thoai || 0} hội thoại, ${ct.so_cong_viec || 0} việc → ${esc(sau.nguoi || "")}</span>`
      + (ct.khong_chuyen_duoc ? ` <span class="pill pill--warn">${ct.khong_chuyen_duoc} hội thoại không chuyển được</span>` : "");
  } else if (d.loai === "nguoi_dung.dat_lai_mat_khau") {
    // Không bao giờ có mật khẩu ở đây — máy chủ không ghi nó (có test canh).
    them = `<span class="pill pill--warn">${ct.tu_sinh ? "hệ thống tạo mật khẩu tạm" : "quản trị tự đặt mật khẩu tạm"}</span>`
      + ` <span class="pill">đăng xuất ${ct.so_phien_thu_hoi || 0} phiên</span>`
      + ' <span class="pill">phải đổi ở lần đăng nhập tới</span>';
  } else if (d.loai.startsWith("vai_tro.")) {
    if (truoc.ten && sau.ten && truoc.ten !== sau.ten) {
      them += `<span class="pill">Tên: ${esc(truoc.ten)} → ${esc(sau.ten)}</span> `;
    }
    them += [nsvPill(ct.them, "+", ""), nsvPill(ct.bot, "−", "pill--warn")].filter(Boolean).join(" ");
    if (sau.phai_doi_mat_khau) them += ' <span class="pill">phải đổi mật khẩu lần đầu</span>';
    if (ct.nguoi_anh_huong && ct.nguoi_anh_huong.length) {
      them += ` <span class="pill">ảnh hưởng: ${esc(ct.nguoi_anh_huong.join(", "))}</span>`;
    } else if (ct.so_nguoi_anh_huong) {
      them += ` <span class="pill">${ct.so_nguoi_anh_huong} người đang mang</span>`;
    }
  }
  return them;
}

function nsvDongLichSu(d) {
  const ct = d.chi_tiet || {}, sau = ct.sau || {};
  const doiTuong = ct.ten || ct.ten_dang_nhap || ct.ten_moi || "";
  const them = nsvTomTatLichSu(d);
  return `<div class="row">
    <span class="row__flag row__flag--${(ct.bot || []).length || sau.khoa ? "assist" : "auto"}"></span>
    <div class="row__main">
      <b>${esc(d.nhan)}${doiTuong ? ": " + esc(doiTuong) : ""}</b>
      <span class="row__sub">bởi ${esc(d.nguoi_lam)} · ${nsvNgay(d.luc)}</span>
      ${them ? `<div class="nsv-doi">${them}</div>` : ""}
    </div>
  </div>`;
}

async function nsvVeLichSu(el, loai = "tat_ca", refId = "", gioiHan = 60) {
  if (!el) return;
  try {
    const d = await api(`/nhan-su/lich-su?loai=${encodeURIComponent(loai)}&limit=${gioiHan}`
      + (refId ? `&ref_id=${encodeURIComponent(refId)}` : ""));
    el.innerHTML = d.lich_su.length
      ? d.lich_su.map(nsvDongLichSu).join("")
      : '<p class="empty">Chưa có thay đổi nào về nhân sự hay phân quyền.</p>';
  } catch (err) {
    el.innerHTML = `<p class="empty">Không tải được lịch sử: ${esc(err.message)}</p>`;
  }
}

/* ---------------- dùng chung: chuyển việc, khoá, mở khoá (mục 13.8, UX-13-05) ---------------- */

function nsvLietKeViec(viec) {
  const ht = viec.hoi_thoai.slice(0, 5).map((h) => `Hội thoại với ${h.khach || "khách"}${h.kenh ? " · " + h.kenh : ""}`);
  const cv = viec.cong_viec.slice(0, 5).map((v) => `Việc “${v.tieu_de}”${v.han ? " · hạn " + nsvNgay(v.han) : ""}`);
  const con = viec.tong - ht.length - cv.length;
  return [...ht, ...cv, ...(con > 0 ? [`… và ${con} mục khác`] : [])];
}

function nsvNguoiNhanViec(n) {
  return nsv.nguoi.filter((x) => !x.khoa && x.id !== n.id).map((x) => ({
    value: x.id, label: `Chuyển cho ${x.ho_ten || x.ten_dang_nhap} (${x.ten_dang_nhap})` }));
}

async function nsvChuyenViecThat(n, viec, nguoiNhan) {
  try {
    const kq = await api(`/nguoi-dung/${n.id}/chuyen-viec`, {
      method: "POST",
      body: JSON.stringify({
        nguoi_nhan: nguoiNhan,
        hoi_thoai: viec.so_hoi_thoai > 0,
        cong_viec: viec.so_cong_viec > 0,
      }),
    });
    toast(`Đã chuyển ${kq.so_hoi_thoai} hội thoại và ${kq.so_cong_viec} việc cho ${kq.nguoi_nhan}.`);
    return kq;
  } catch (err) {
    toast(err.message, true);
    return null;
  }
}

/* Chuyển việc KHÔNG kèm khoá (nút "Chuyển việc"). Khi khoá thì nsvKhoa tự hỏi
   chuyển việc trong CÙNG hộp xác nhận khoá — không còn hai hộp nối nhau. */
async function nsvHoiChuyenViec(n, viec) {
  if (!nsv.nguoi.length) await nsvTaiDuLieu();
  const ten = n.ho_ten || n.ten_dang_nhap;
  const nhan = nsvNguoiNhanViec(n);
  if (!nhan.length) { toast("Không còn ai đang làm để nhận việc.", true); return null; }
  const d = await hoiHop({
    tieu_de: `Chuyển việc của ${ten}`,
    phu: `${ten} đang giữ ${viec.so_hoi_thoai} hội thoại và ${viec.so_cong_viec} việc chưa xong.`,
    canh_bao: { tieu_de: "Sẽ chuyển:", muc: nsvLietKeViec(viec) },
    truong: [{ name: "nguoi_nhan", label: "Chuyển cho", type: "select", required: true,
               value: nhan[0].value, options: nhan }],
    nut: "Chuyển việc",
  });
  if (!d || !d.nguoi_nhan) return null;
  return nsvChuyenViecThat(n, viec, d.nguoi_nhan);
}

/* Khoá / mở khoá. Khoá thì hỏi về VIỆC ĐANG GIỮ ngay trong hộp xác nhận —
 * máy chủ cũng chặn (409 `can_chuyen_viec`) nên gọi thẳng API hay màn cũ
 * đều gặp cùng câu hỏi. Một hộp nói đủ: điều sẽ xảy ra, việc nào đang treo,
 * chuyển cho ai. Trước đây là hộp chuyển việc rồi thêm một confirm() nữa. */
async function nsvKhoa(n, xong) {
  if (n.khoa) return nsvMoKhoa(n, xong);
  const ten = n.ten_dang_nhap;
  const hoTen = n.ho_ten || ten;
  if (!nsv.nguoi.length) await nsvTaiDuLieu();
  let viec;
  try { viec = await api(`/nguoi-dung/${n.id}/viec-dang-giu`); } catch (err) { toast(err.message, true); return; }
  const nhan = nsvNguoiNhanViec(n);
  const d = await hoiHop({
    tieu_de: `Khoá tài khoản ${hoTen}?`,
    phu: `${ten}${n.email ? " · " + n.email : ""}`,
    anh_huong: ["Mọi phiên đang mở của họ bị đăng xuất ngay lập tức.",
                "Họ không đăng nhập được cho tới khi được mở khoá.",
                "Tài khoản, vai trò và lịch sử giữ nguyên — không xoá gì."],
    canh_bao: viec.tong ? {
      tieu_de: `${hoTen} đang giữ ${viec.so_hoi_thoai} hội thoại và ${viec.so_cong_viec} việc chưa xong — `
        + "khoá mà không chuyển là khách của họ chờ mà không ai trả lời:",
      muc: nsvLietKeViec(viec) } : null,
    truong: viec.tong ? [{
      name: "nguoi_nhan", label: "Việc đang giữ", type: "select", required: true,
      value: nhan.length ? nhan[0].value : "__de_lai__",
      options: [...nhan, { value: "__de_lai__", label: "Không chuyển — khoá và để lại việc (khách có thể phải chờ)" }],
    }] : [],
    nut: viec.tong ? "Xác nhận khoá" : "Khoá tài khoản",
    nguy_hiem: true,
  });
  if (!d) return;
  let boQua = false;
  if (viec.tong && d.nguoi_nhan === "__de_lai__") {
    boQua = true;
  } else if (viec.tong) {
    const kq = await nsvChuyenViecThat(n, viec, d.nguoi_nhan);
    if (!kq) { if (xong) await xong(); return; }
    if (kq.khong_chuyen_duoc && kq.khong_chuyen_duoc.length) {
      // Kết quả MỚI từ máy chủ (luật giao từ chối vài hội thoại) — chỉ hỏi
      // lại khi thật sự có chuyện, và nói rõ từng hội thoại vì sao.
      const tiep = await hoiHop({
        tieu_de: `${kq.khong_chuyen_duoc.length} hội thoại KHÔNG chuyển được`,
        canh_bao: { tieu_de: `Các hội thoại này vẫn nằm ở ${hoTen}:`,
                    muc: kq.khong_chuyen_duoc.map((x) => `${x.khach || "khách"}: ${x.ly_do}`) },
        anh_huong: ["Khoá ngay và để lại các hội thoại ấy — giao lại bằng tay ở màn Hội thoại."],
        nut: "Vẫn khoá", nguy_hiem: true,
      });
      if (!tiep) { if (xong) await xong(); return; }
      boQua = true;
    }
  }
  try {
    await api(`/nguoi-dung/${encodeURIComponent(ten)}/khoa?khoa=true${boQua ? "&bo_qua_viec=true" : ""}`,
              { method: "POST" });
    toast(`Đã khoá ${ten} và đăng xuất mọi phiên.`);
  } catch (err) {
    toast(err.message, true);
    // Ai đó vừa giao thêm việc cho người này giữa lúc đang hỏi: hỏi lại.
    if (err.chi_tiet && err.chi_tiet.can_chuyen_viec) return nsvKhoa(n, xong);
  }
  if (xong) await xong();
}

/* Mở khoá (SEC-13-01). Tài khoản mang vai trò có quyền nhạy cảm — "Quản trị"
 * là ví dụ đo được trên dữ liệu thật — thì hộp nói rõ VAI TRÒ NÀO, QUYỀN
 * GÌ, và bắt gõ lại tên đăng nhập: mở khoá như thế là trao lại các quyền ấy
 * ngay lập tức. Máy chủ cũng chặn (409 `can_xac_nhan_nhay_cam`). */
function nsvHoiMoKhoa(n, nc) {
  const hoTen = n.ho_ten || n.ten_dang_nhap;
  const ds = Object.entries(nc || {});
  const soNc = Object.keys(nsv.nhayCam).length;
  return hoiHop({
    tieu_de: `Mở khoá ${hoTen}?`,
    phu: `${n.ten_dang_nhap}${(n.vai_tro_ten || []).length ? " · vai trò: " + n.vai_tro_ten.join(", ") : ""}`,
    anh_huong: ["Họ đăng nhập lại được ngay bằng mật khẩu hiện có.",
                "Mọi quyền của các vai trò họ đang mang có hiệu lực lại ngay."],
    canh_bao: ds.length ? {
      tieu_de: "Tài khoản này đang mang vai trò có QUYỀN NHẠY CẢM — mở khoá là trao lại các quyền ấy ngay:",
      muc: [...ds.map(([v, q]) => `${v}: ${soNc && q.length >= soNc
        ? "toàn bộ quyền nhạy cảm (cấp quyền, cấu hình AI, xoá dữ liệu khách…)"
        : q.map(nsvNhanQuyen).join("; ")}`),
            "Tài khoản chỉ cần xem? Bấm Quay lại, Sửa và gỡ vai trò thừa TRƯỚC khi mở khoá."],
    } : null,
    go_xac_nhan: ds.length ? n.ten_dang_nhap : "",
    nut: ds.length ? "Vẫn mở khoá" : "Mở khoá",
    nguy_hiem: ds.length > 0,
  });
}

async function nsvMoKhoa(n, xong) {
  const ten = n.ten_dang_nhap;
  const goi = (xacNhan) => api(`/nguoi-dung/${encodeURIComponent(ten)}/khoa?khoa=false`
    + (xacNhan ? "&xac_nhan_nhay_cam=true" : ""), { method: "POST" });
  const nc = nsvVaiNhayCam(n);
  if (!(await nsvHoiMoKhoa(n, nc))) return;
  try {
    await goi(Object.keys(nc).length > 0);
    toast(`Đã mở khoá ${ten}.`);
  } catch (err) {
    // Máy chủ thấy vai trò nhạy cảm mà danh sách trên màn hình chưa có (ai
    // đó vừa gán): hỏi lại theo danh sách CỦA MÁY CHỦ, không tự xác nhận hộ.
    if (err.chi_tiet && err.chi_tiet.can_xac_nhan_nhay_cam) {
      if (await nsvHoiMoKhoa(n, err.chi_tiet.vai_tro || {})) {
        try { await goi(true); toast(`Đã mở khoá ${ten}.`); } catch (e2) { toast(e2.message, true); }
      }
    } else {
      toast(err.message, true);
    }
  }
  if (xong) await xong();
}

/* ---------------- dùng chung: đặt lại mật khẩu (UX-13-07) ---------------- */

/* Quản trị KHÔNG cần biết mật khẩu mới: để trống thì máy chủ tạo, hiện MỘT
 * lần trong hộp này rồi xoá khỏi trang (hoiDong dọn #hoiKhoi). Người nhận
 * bị bắt đổi ngay lần đăng nhập tới — mật khẩu tạm là thứ người khác biết. */
async function nsvDatLaiMatKhau(n, xong) {
  const ten = n.ten_dang_nhap;
  const d = await hoiHop({
    tieu_de: `Đặt lại mật khẩu cho ${n.ho_ten || ten}?`,
    phu: ten,
    anh_huong: ["Mật khẩu hiện tại của họ thôi dùng được ngay.",
                "Mọi thiết bị đang đăng nhập bằng tài khoản này bị đăng xuất.",
                "Lần đăng nhập tới, họ phải đặt mật khẩu mới trước khi dùng dashboard.",
                "Lịch sử ghi ai đặt lại và lúc nào — không ghi mật khẩu."],
    truong: [{ name: "mat_khau_tam", type: "password", label: "Mật khẩu tạm",
               hint: "để trống để hệ thống tự tạo (khuyên dùng)", minlength: 8, maxlength: 200 }],
    nut: "Đặt lại mật khẩu", nguy_hiem: true,
  });
  if (!d) return;
  let kq;
  try {
    kq = await api(`/nguoi-dung/${n.id}/dat-lai-mat-khau`, {
      method: "POST", body: JSON.stringify({ mat_khau_tam: d.mat_khau_tam || null }),
    });
  } catch (err) { toast(err.message, true); return; }
  await hoiHop({
    tieu_de: kq.mat_khau_tam ? `Mật khẩu tạm của ${ten}` : `Đã đặt lại mật khẩu cho ${ten}`,
    phu: kq.mat_khau_tam ? "Chỉ hiện MỘT lần ở đây, không lưu ở đâu khác — chép lại ngay."
      : "Mật khẩu tạm là mật khẩu bạn vừa gõ.",
    bi_mat: kq.mat_khau_tam || "",
    anh_huong: [`Đã đăng xuất ${kq.so_phien_thu_hoi} phiên đang mở.`,
                "Báo mật khẩu cho họ qua kênh riêng (gặp trực tiếp, gọi điện) — không gửi vào nhóm chat chung.",
                `Họ đăng nhập bằng “${ten}” và mật khẩu tạm, rồi đặt mật khẩu mới ngay.`],
    nut: "Tôi đã ghi lại", an_huy: true,
  });
  if (xong) await xong();
}
/* ======================== TAB "NHÂN VIÊN" (24-nhan-su.js giữ phần dùng chung) ========================
 *
 * Danh sách TÁCH khỏi việc tạo/sửa (UX-13-01): trang chỉ còn ô tìm + bộ lọc
 * + các dòng ngắn; thêm, sửa, xem chi tiết và quyền mở trong ngăn kéo bên
 * phải. Mỗi dòng: thông tin người ở trên, vai trò ở dưới, MỘT nút chính
 * (Chi tiết) và các thao tác còn lại trong menu "⋯" — 4 nút cùng 3 nhãn vai
 * trò trên một hàng là thứ đã đo được rớt dòng ở 375px (UX-13-06).
 */

const nsvLoc = { chu: "", vai: "", tt: "" };

/* Nhãn vai trò: vai trò cấp quyền nhạy cảm tô đỏ ngay trên dòng — quản trị
   lướt danh sách là thấy ai đang cầm chìa khoá gì, không phải mở từng người. */
function nsvNhanVai(n) {
  const nc = nsvVaiNhayCam(n);
  return (n.vai_tro_ten || []).map((t) => nc[t]
    ? `<span class="pill pill--halt" title="Cấp quyền nhạy cảm: ${esc(nc[t].map(nsvNhanQuyen).join("; "))}">${esc(t)}</span>`
    : `<span class="pill">${esc(t)}</span>`).join(" ")
    + (n.vai_tro_ngung || []).map((t) =>
      ` <span class="pill pill--warn" title="Vai trò đã ngừng dùng — không cấp quyền nào">${esc(t)} · ngừng dùng</span>`).join("")
    || '<span class="pill pill--warn">chưa có vai trò nào</span>';
}

/* Các thao tác trên một người — dùng cho cả menu "⋯" trên dòng lẫn hàng nút
   trong ngăn kéo chi tiết. `lop` là class của từng nút, `lopNguy` cho Khoá. */
function nsvNutThaoTac(n, lop, lopNguy) {
  if (!nsvCo("nguoi_dung.sua")) return "";
  const vuot = nsvVuotQuyen(n);
  const khoa = vuot.length ? ` disabled title="Người này có quyền bạn không có (${esc(vuot.slice(0, 4).map(nsvNhanQuyen).join("; "))}${vuot.length > 4 ? "…" : ""}) — chỉ người có đủ các quyền ấy mới làm được."` : "";
  const giu = Number(n.so_hoi_thoai_giu || 0) + Number(n.so_viec_chua_xong || 0);
  const minh = n.id === state.toiId;
  return `<button type="button" class="${lop}" data-nsv-sua="${esc(n.id)}"${khoa}>Sửa thông tin &amp; vai trò</button>
    ${giu ? `<button type="button" class="${lop}" data-nsv-chuyen="${esc(n.id)}"${khoa}>Chuyển việc đang giữ</button>` : ""}
    ${minh ? "" : `<button type="button" class="${lop}" data-nsv-dat-lai-mk="${esc(n.id)}"${khoa}>Đặt lại mật khẩu</button>`}
    ${minh ? "" : `<button type="button" class="${lopNguy}" data-nsv-khoa="${esc(n.id)}"${khoa}>${n.khoa ? "Mở khoá tài khoản" : "Khoá tài khoản"}</button>`}`;
}

function nsvMenuNguoi(n) {
  const nut = nsvNutThaoTac(n, "nsv-menu__muc", "nsv-menu__muc is-nguy");
  return nut ? `<details class="nsv-menu">
    <summary class="btn btn--sm btn--ghost" aria-label="Thao tác khác với ${esc(n.ten_dang_nhap)}">⋯</summary>
    <div class="nsv-menu__ds">${nut}</div>
  </details>` : "";
}

function nsvDongNguoi(n) {
  const giu = Number(n.so_hoi_thoai_giu || 0);
  const viec = Number(n.so_viec_chua_xong || 0);
  const ganViec = giu || viec
    ? ` <span class="pill${n.khoa ? " pill--warn" : ""}">giữ ${giu} hội thoại · ${viec} việc</span>` : "";
  return `<div class="row nsv-dong">
    <span class="row__flag row__flag--${n.khoa ? "halt" : (n.vai_tro_ten || []).length ? "auto" : "assist"}"></span>
    <div class="row__main">
      <div class="nsv-ten"><b>${esc(n.ho_ten || n.ten_dang_nhap)}</b>
        <span class="tag tag--${n.khoa ? "halt" : "auto"}">${n.khoa ? "Đã khoá" : "Đang làm"}</span></div>
      <span class="row__sub">${esc(n.ten_dang_nhap)}${n.email ? " · " + esc(n.email) : ""}
        · ${n.dang_nhap_cuoi ? "vào lần cuối " + nsvNgay(n.dang_nhap_cuoi) : "chưa đăng nhập lần nào"}</span>
      <div class="nsv-vai">${nsvNhanVai(n)}${ganViec}</div>
    </div>
    <div class="row__side">
      <span class="row__nut">
        <button type="button" class="btn btn--sm" data-nsv-chi-tiet="${esc(n.id)}">Chi tiết</button>
        ${nsvMenuNguoi(n)}
      </span>
    </div>
  </div>`;
}

/* ---------------- tìm và lọc (UX-13-03) ---------------- */

function nsvHopLoc(n) {
  if (nsvLoc.chu) {
    const k = nsvBoDau(nsvLoc.chu).trim();
    const chu = nsvBoDau([n.ho_ten, n.ten_dang_nhap, n.email, ...(n.vai_tro_ten || [])].join(" "));
    if (!chu.includes(k)) return false;
  }
  if (nsvLoc.vai === "__chua__" && (n.vai_tro_ten || []).length) return false;
  if (nsvLoc.vai && nsvLoc.vai !== "__chua__" && !(n.vai_tro_id || []).includes(nsvLoc.vai)) return false;
  if (nsvLoc.tt === "dang_lam" && n.khoa) return false;
  if (nsvLoc.tt === "khoa" && !n.khoa) return false;
  if (nsvLoc.tt === "giu_viec" && !(Number(n.so_hoi_thoai_giu || 0) + Number(n.so_viec_chua_xong || 0))) return false;
  if (nsvLoc.tt === "nhay_cam" && !Object.keys(nsvVaiNhayCam(n)).length) return false;
  return true;
}

function nsvVeDs(el) {
  const ds = nsv.nguoi.filter(nsvHopLoc);
  const loc = nsvLoc.chu || nsvLoc.vai || nsvLoc.tt;
  el.querySelector("[data-nsv-ket-qua]").textContent = loc ? `${ds.length}/${nsv.nguoi.length} người` : "";
  el.querySelector("[data-nsv-ds]").innerHTML = ds.length ? ds.map(nsvDongNguoi).join("")
    : nsv.nguoi.length ? '<p class="empty">Không ai khớp bộ lọc.</p>' : '<p class="empty">Chưa có nhân viên nào.</p>';
}

/* ---------------- form thêm / sửa (UX-13-04) ---------------- */

/* Tóm tắt QUYỀN HIỆU LỰC của các vai trò đang tick, vẽ lại mỗi lần tick.
 * Trước đây chỉ có ô tick tên vai trò: tick nhầm "Quản trị" là trao toàn
 * quyền mà màn hình không nói gì. */
function nsvTomTatVai(ids) {
  const vai = ids.map((id) => nsv.vaiTro.find((v) => v.id === id)).filter(Boolean);
  if (!vai.length) {
    return `<div class="nsv-tt-quyen is-trong"><b>Chưa chọn vai trò nào</b> — tài khoản đăng nhập
      được nhưng mọi màn đều trống.</div>`;
  }
  const dung = vai.filter((v) => v.dang_dung !== false);
  const co = new Set(dung.flatMap(nsvQuyenCuaVai));
  const nc = [...co].filter(nsvLaNhayCam);
  const qt = dung.filter((v) => v.toan_quyen);
  const nhom = nsv.nhom.map((g) => {
    const k = g.quyen.filter((q) => co.has(q.ma)).length;
    return k ? `<span class="nsv-chip">${esc(g.ten)} <b>${k}/${g.quyen.length}</b></span>` : "";
  }).join("");
  return `<div class="nsv-tt-quyen">
    <div><b>Quyền hiệu lực: ${co.size}</b> · từ ${dung.map((v) => esc(v.ten)).join(" + ") || "—"}</div>
    ${qt.length ? `<div class="nsv-canh" role="alert"><b>“${esc(qt[0].ten)}” cấp TOÀN BỘ quyền</b> — kể
      cả cấp quyền cho người khác, đổi cấu hình AI và xoá vĩnh viễn dữ liệu khách. Chỉ gán cho
      người chịu trách nhiệm cả hệ thống.</div>`
    : nc.length ? `<div class="nsv-canh" role="alert"><b>${nc.length} quyền nhạy cảm:</b><ul>${
      nc.map((m) => `<li>${esc(nsvNhanQuyen(m))} — ${esc(nsv.nhayCam[m])}</li>`).join("")}</ul></div>` : ""}
    <div class="nsv-tt-quyen__nhom">${nhom}</div>
  </div>`;
}

/* MỘT form cho cả thêm và sửa, vai trò là ô TICK (một người nhiều vai trò).
   Vai trò đã ngừng dùng: người đang mang thì vẫn hiện đã tick (gỡ được),
   người chưa mang thì khoá — máy chủ cũng từ chối gán mới. Vai trò mạnh hơn
   người thao tác cũng khoá sẵn, kèm lý do (`chan_cap_vuot`). */
function nsvFormNguoi(n) {
  const moi = !n;
  const dangCo = new Set(n ? n.vai_tro_id || [] : []);
  const vaiO = nsv.vaiTro.map((v) => {
    const vuot = state.toiQuyen ? nsvQuyenCuaVai(v).filter((q) => !state.toiQuyen.has(q)) : [];
    const khoa = !dangCo.has(v.id) && (v.dang_dung === false || vuot.length);
    const nc = nsvQuyenCuaVai(v).filter(nsvLaNhayCam).length;
    return `<label class="quyen__o${nc ? " is-nhay-cam" : ""}">
      <input type="checkbox" name="vai_tro" value="${esc(v.id)}"${dangCo.has(v.id) ? " checked" : ""}${khoa ? " disabled" : ""}>
      <span>${esc(v.ten)}${v.dang_dung === false ? " · ngừng dùng" : ""}</span>
      ${v.toan_quyen ? '<span class="pill pill--halt">toàn quyền</span>' : nc ? `<span class="pill pill--halt">${nc} nhạy cảm</span>` : ""}
      <small>${vuot.length && !dangCo.has(v.id) ? "vượt quyền của bạn — không gán được" : esc(v.mo_ta || "")}</small></label>`;
  }).join("");
  return `<form class="form nsv-form" data-nsv-form-nguoi="${moi ? "" : esc(n.id)}">
    <div class="form__row">
      ${moi ? `<label class="field"><span>Tên đăng nhập</span>
        <input name="ten_dang_nhap" required minlength="3" maxlength="64" autocomplete="off" placeholder="lan.nv"></label>`
        : `<label class="field"><span>Tên đăng nhập <em class="hint">không đổi được — nhật ký cũ trỏ vào nó</em></span>
        <input value="${esc(n.ten_dang_nhap)}" disabled></label>`}
      <label class="field"><span>Họ tên</span>
        <input name="ho_ten" required maxlength="120" value="${esc(n ? n.ho_ten : "")}" autocomplete="off"></label>
    </div>
    <div class="form__row">
      <label class="field"><span>Email <em class="hint">không bắt buộc</em></span>
        <input name="email" type="email" maxlength="200" value="${esc(n ? n.email || "" : "")}" autocomplete="off"></label>
      ${moi ? `<label class="field"><span>Mật khẩu ban đầu</span>
        <input name="mat_khau" type="password" autocomplete="new-password" minlength="8" required></label>` : ""}
    </div>
    ${moi ? `<label class="quyen__o"><input type="checkbox" name="phai_doi_mat_khau" value="1" checked>
      <span>Bắt đổi mật khẩu ở lần đăng nhập đầu</span>
      <small>mật khẩu ban đầu là thứ bạn biết — bỏ tick chỉ khi họ tự gõ nó ngay trước mặt bạn</small></label>` : ""}
    <fieldset class="quyen__nhom"><legend>Vai trò <em class="hint">quyền = hợp quyền mọi vai trò đang dùng</em></legend>
      ${vaiO}
    </fieldset>
    <div data-nsv-tom-tat>${nsvTomTatVai([...dangCo])}</div>
    <div class="row__nut">
      <button type="submit" class="btn btn--sm btn--primary">${moi ? "Tạo tài khoản" : "Lưu"}</button>
      <button type="button" class="btn btn--sm btn--ghost" data-nsv-ngan-dong>Huỷ</button>
    </div>
  </form>`;
}

/* Lưu mà THÊM vai trò cấp quyền nhạy cảm (so với trước) thì hỏi một lần nữa,
   nói rõ quyền gì. Bản tóm tắt ở trên là để đọc; hộp này là để dừng tay. */
async function nsvXacNhanVaiNhayCam(cu, moi, ten) {
  const quyenCu = new Set(cu.map((id) => nsv.vaiTro.find((v) => v.id === id)).flatMap(nsvQuyenCuaVai));
  const them = moi.map((id) => nsv.vaiTro.find((v) => v.id === id)).filter((v) => v && !cu.includes(v.id));
  const muc = them.map((v) => [v, nsvQuyenCuaVai(v).filter((q) => nsvLaNhayCam(q) && !quyenCu.has(q))])
    .filter(([, q]) => q.length)
    .map(([v, q]) => `${v.ten}: ${v.toan_quyen ? "TOÀN BỘ quyền của hệ thống" : q.map(nsvNhanQuyen).join("; ")}`);
  if (!muc.length) return true;
  return !!(await hoiHop({
    tieu_de: `Cấp quyền nhạy cảm cho ${ten}?`,
    canh_bao: { tieu_de: "Vai trò vừa thêm cấp các quyền nhạy cảm sau, có hiệu lực ngay ở thao tác kế tiếp của họ:", muc },
    anh_huong: ["Thay đổi được ghi vào Lịch sử nhân sự & phân quyền, kèm tên bạn."],
    nut: "Vẫn cấp", nguy_hiem: true,
  }));
}

async function nsvLuuNguoi(f) {
  const id = f.dataset.nsvFormNguoi;
  const d = Object.fromEntries(new FormData(f).entries());
  const vai = $$('input[name="vai_tro"]:checked', f).map((i) => i.value);
  const cu = id ? (nsv.nguoi.find((x) => x.id === id) || {}).vai_tro_id || [] : [];
  const ten = String(d.ho_ten || d.ten_dang_nhap || "người này").trim();
  if (!(await nsvXacNhanVaiNhayCam(cu, vai, ten))) return null;
  const nut = f.querySelector("button[type=submit]");
  nut.disabled = true;
  try {
    if (!id) {
      const kq = await api("/nguoi-dung", {
        method: "POST",
        body: JSON.stringify({
          ten_dang_nhap: String(d.ten_dang_nhap || "").trim(),
          mat_khau: d.mat_khau, ho_ten: String(d.ho_ten || "").trim(),
          email: String(d.email || "").trim() || null, vai_tro_ids: vai,
          phai_doi_mat_khau: !!d.phai_doi_mat_khau,
        }),
      });
      toast(`Đã tạo tài khoản ${kq.ten_dang_nhap}.`);
      return { taoMoi: kq };
    }
    await api(`/nguoi-dung/${id}`, {
      method: "PUT",
      body: JSON.stringify({ ho_ten: String(d.ho_ten || "").trim(),
                             email: String(d.email || "").trim() || null }),
    });
    if ([...cu].sort().join() !== [...vai].sort().join()) {
      await api(`/nguoi-dung/${id}/vai-tro`, { method: "PUT", body: JSON.stringify({ vai_tro: vai }) });
    }
    toast("Đã lưu.");
    return {};
  } catch (err) {
    toast(err.message, true);
    nut.disabled = false;
    return null;
  }
}

/* Hướng dẫn bàn giao sau khi tạo (UX-13-07, MD-UX-13-05): nằm YÊN tới khi
   người tạo bấm Đóng. Toast 4 giây cũ biến mất trước khi kịp đọc — và
   "chưa có vai trò nên mọi màn đều trống" là câu không được phép lỡ. */
function nsvBanGiao(kq) {
  const vai = kq.vai_tro_ten || [];
  return `<div class="nsv-ban-giao" role="status">
    <div class="nsv-ban-giao__dau"><b>Đã tạo tài khoản ${esc(kq.ten_dang_nhap)} — việc cần làm để bàn giao</b>
      <button type="button" class="btn btn--sm btn--ghost" data-nsv-dong-ban-giao>Đóng</button></div>
    <ol>
      <li>Báo tên đăng nhập <code>${esc(kq.ten_dang_nhap)}</code> và mật khẩu ban đầu cho
        ${esc(kq.ho_ten || kq.ten_dang_nhap)} qua kênh riêng (gặp trực tiếp, gọi điện) — không gửi vào nhóm chat chung.</li>
      <li>${kq.phai_doi_mat_khau ? "Lần đăng nhập đầu, họ sẽ phải đặt mật khẩu mới trước khi dùng dashboard."
        : "Nhắc họ đổi mật khẩu ngay lần đầu vào (mục “đổi mật khẩu” dưới tên họ ở thanh bên)."}</li>
      <li>${vai.length ? `Vai trò: <b>${esc(vai.join(", "))}</b>.`
        : "<b>Chưa có vai trò</b>: họ đăng nhập được nhưng mọi màn đều trống — mở Sửa để gán."}</li>
      <li>Cần trả lời khách thì họ phải là thành viên kênh — kiểm ở Cấu hình chung → Kết nối.</li>
    </ol>
  </div>`;
}

/* ---------------- chi tiết một người (UX-13-01/02) ---------------- */

async function nsvChiTiet(el, n) {
  let q;
  try { q = await api(`/nguoi-dung/${n.id}/quyen`); } catch (err) { toast(err.message, true); return; }
  const tt = [
    ["Tên đăng nhập", n.ten_dang_nhap], ["Email", n.email || "—"],
    ["Trạng thái", n.khoa ? "Đã khoá" : "Đang làm"], ["Tạo lúc", nsvNgay(n.tao_luc)],
    ["Vào lần cuối", n.dang_nhap_cuoi ? nsvNgay(n.dang_nhap_cuoi) : "chưa đăng nhập lần nào"],
    ["Kênh", `${n.so_kenh || 0} kênh · đọc SĐT/email khách ở ${n.so_kenh_pii || 0} kênh`],
    ["Đang giữ", `${n.so_hoi_thoai_giu || 0} hội thoại · ${n.so_viec_chua_xong || 0} việc chưa xong`],
  ];
  nsvMoNgan(el, n.ho_ten || n.ten_dang_nhap, `<div class="nsv-ct">
    <dl class="nsv-tt">${tt.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    <h3 class="nsv-ct__muc">Vai trò</h3>
    <div class="nsv-vai">${nsvNhanVai(n)}</div>
    ${nsvCo("nguoi_dung.sua") ? `<div class="row__nut nsv-ct__nut">${
      nsvNutThaoTac(n, "btn btn--sm btn--ghost", "btn btn--sm btn--halt")}</div>` : ""}
    <h3 class="nsv-ct__muc">Quyền hiệu lực</h3>
    ${nsvVeQuyenNguoi(q)}
    <h3 class="nsv-ct__muc">Lịch sử gần đây</h3>
    <div class="rows" data-nsv-ls-nguoi><p class="empty">Đang tải…</p></div>
  </div>`);
  nsvVeLichSu(el.querySelector("[data-nsv-ls-nguoi]"), "tat_ca", n.id, 10);
}

async function nsvVeNhanVien(el) {
  await nsvTaiDuLieu();
  // Hiện nút theo quyền ở MỖI lần vẽ, không lúc gắn: tab mở thẳng từ địa chỉ
  // có thể gắn trước khi biết quyền, và nút ẩn từ lúc ấy thì ẩn mãi.
  el.querySelector("[data-nsv-them]").hidden = !nsvCo("nguoi_dung.sua");
  const ds = nsv.nguoi;
  const dangLam = ds.filter((n) => !n.khoa).length;
  const chuaVai = ds.filter((n) => !(n.vai_tro_ten || []).length).length;
  el.querySelector("[data-nsv-dem]").textContent = [`${ds.length} tài khoản`, `${dangLam} đang làm`,
    ds.length - dangLam ? `${ds.length - dangLam} đã khoá` : "",
    chuaVai ? `${chuaVai} chưa có vai trò` : ""].filter(Boolean).join(" · ");
  const sel = el.querySelector("[data-nsv-loc-vai]");
  sel.innerHTML = '<option value="">Mọi vai trò</option>'
    + nsv.vaiTro.map((v) => `<option value="${esc(v.id)}">${esc(v.ten)}${v.dang_dung === false ? " (ngừng dùng)" : ""}</option>`).join("")
    + '<option value="__chua__">Chưa có vai trò</option>';
  sel.value = nsvLoc.vai;
  if (sel.value !== nsvLoc.vai) nsvLoc.vai = "";
  nsvVeDs(el);
}

GAN_TAB["ns-nhan-vien"] = async (el) => {
  el.innerHTML = `<section class="panel nsv-panel">
    <div class="nsv-dau">
      <h2 class="panel__head">Nhân viên</h2>
      <button type="button" class="btn btn--sm btn--primary" data-nsv-them hidden>Thêm nhân viên</button>
    </div>
    <p class="panel__note nsv-ghi" data-nsv-dem>đang tải…</p>
    <div data-nsv-ban-giao></div>
    <div class="nsv-loc" role="search">
      <input type="search" class="nsv-tim" data-nsv-tim-nguoi autocomplete="off"
             placeholder="Tìm tên, email, tên đăng nhập, vai trò…" aria-label="Tìm nhân viên">
      <select data-nsv-loc-vai aria-label="Lọc theo vai trò"></select>
      <select data-nsv-loc-tt aria-label="Lọc theo trạng thái">
        <option value="">Mọi trạng thái</option><option value="dang_lam">Đang làm</option>
        <option value="khoa">Đã khoá</option><option value="giu_viec">Đang giữ việc</option>
        <option value="nhay_cam">Có quyền nhạy cảm</option>
      </select>
      <span class="nsv-loc__dem" data-nsv-ket-qua></span>
    </div>
    <div class="rows" data-nsv-ds><p class="empty">Đang tải…</p></div>
  </section>${nsvKhungNgan()}`;
  const veLai = () => nsvVeNhanVien(el).catch((err) => toast(err.message, true));
  const theoId = (id) => nsv.nguoi.find((x) => x.id === id);
  const ngan = el.querySelector("[data-nsv-ngan]");
  el.addEventListener("click", async (e) => {
    const tim = (k) => e.target.closest(`[${k}]`);
    // Bấm bất cứ đâu NGOÀI nút "⋯" của một menu (kể cả chọn một mục trong
    // nó) là đóng menu ấy; bấm đúng nút "⋯" thì để <details> tự bật/tắt.
    $$("details.nsv-menu[open]", el).forEach((m) => {
      if (!m.querySelector("summary").contains(e.target)) m.open = false;
    });
    if (tim("data-nsv-them")) {
      nsvMoNgan(el, "Thêm nhân viên", nsvFormNguoi(null));
    } else if (tim("data-nsv-chi-tiet")) {
      await nsvChiTiet(el, theoId(tim("data-nsv-chi-tiet").dataset.nsvChiTiet));
    } else if (tim("data-nsv-sua")) {
      const n = theoId(tim("data-nsv-sua").dataset.nsvSua);
      nsvMoNgan(el, `Sửa ${n.ho_ten || n.ten_dang_nhap}`, nsvFormNguoi(n));
    } else if (tim("data-nsv-khoa")) {
      nsvDongNgan(ngan);
      await nsvKhoa(theoId(tim("data-nsv-khoa").dataset.nsvKhoa), veLai);
    } else if (tim("data-nsv-dat-lai-mk")) {
      await nsvDatLaiMatKhau(theoId(tim("data-nsv-dat-lai-mk").dataset.nsvDatLaiMk), veLai);
    } else if (tim("data-nsv-chuyen")) {
      const n = theoId(tim("data-nsv-chuyen").dataset.nsvChuyen);
      try {
        const viec = await api(`/nguoi-dung/${n.id}/viec-dang-giu`);
        if (!viec.tong) { toast("Người này không còn giữ việc nào."); return; }
        await nsvHoiChuyenViec(n, viec);
      } catch (err) { toast(err.message, true); }
      nsvDongNgan(ngan);
      await veLai();
    } else if (tim("data-nsv-dong-ban-giao")) {
      el.querySelector("[data-nsv-ban-giao]").innerHTML = "";
    }
  });
  // Đóng menu "⋯" khi bấm ra ngoài tab — <details> tự nó không làm việc này.
  document.addEventListener("click", (e) => {
    if (!el.contains(e.target)) $$("details.nsv-menu[open]", el).forEach((m) => { m.open = false; });
  });
  el.addEventListener("input", (e) => {
    if (e.target.matches("[data-nsv-tim-nguoi]")) { nsvLoc.chu = e.target.value; nsvVeDs(el); }
  });
  el.addEventListener("change", (e) => {
    if (e.target.matches("[data-nsv-loc-vai]")) { nsvLoc.vai = e.target.value; nsvVeDs(el); }
    if (e.target.matches("[data-nsv-loc-tt]")) { nsvLoc.tt = e.target.value; nsvVeDs(el); }
    const f = e.target.closest("[data-nsv-form-nguoi]");
    if (f && e.target.name === "vai_tro") {
      f.querySelector("[data-nsv-tom-tat]").innerHTML =
        nsvTomTatVai($$('input[name="vai_tro"]:checked', f).map((i) => i.value));
    }
  });
  el.addEventListener("submit", async (e) => {
    const f = e.target.closest("[data-nsv-form-nguoi]");
    if (!f) return;
    e.preventDefault();
    const kq = await nsvLuuNguoi(f);
    if (!kq) return;
    nsvDongNgan(ngan);
    if (kq.taoMoi) el.querySelector("[data-nsv-ban-giao]").innerHTML = nsvBanGiao(kq.taoMoi);
    await veLai();
  });
  // Quay lại tab: nạp lại — người khác có thể vừa khoá, vừa gán vai trò.
  // Đang mở ngăn kéo thì thôi: vẽ lại là mất form đang sửa dở.
  el.addEventListener("tab:hien", () => { if (ngan.hidden) veLai(); });
  try { await nsvVeNhanVien(el); } catch (err) {
    el.querySelector("[data-nsv-ds]").innerHTML = `<p class="empty">${esc(err.message)}</p>`;
  }
};
/* ======================== TAB "VAI TRÒ & QUYỀN" và "LỊCH SỬ" ========================
 *
 * Phần dùng chung (bảng tick quyền, ngăn kéo, lịch sử) ở 24-nhan-su.js.
 */

function nsvDongVaiTro(v) {
  const sua = nsvCo("nguoi_dung.sua");
  const soQuyen = v.toan_quyen ? "toàn bộ quyền" : `${v.quyen.length} quyền`;
  const nc = nsvQuyenCuaVai({ ...v, dang_dung: true }).filter(nsvLaNhayCam).length;
  /* Nút Xoá chỉ hiện khi máy chủ sẽ cho xoá (`xoa_duoc`): vai trò từng có
     người mang chỉ NGỪNG DÙNG được — nút bấm vào rồi mới báo 409 dạy người
     ta rằng lỗi là chuyện bình thường. "Xem quyền" có ở MỌI vai trò, kể cả
     Quản trị (UX-12-05): trước đây hàng Quản trị không có nút nào, và câu
     "Quản trị làm được gì" không trả lời được trên màn hình. */
  const nut = [
    `<button type="button" class="btn btn--sm btn--ghost" data-nsv-xem-vai="${esc(v.id)}">Xem quyền</button>`,
    sua && !v.toan_quyen ? `<button type="button" class="btn btn--sm btn--ghost" data-nsv-sua-vai="${esc(v.id)}">Sửa quyền</button>` : "",
    sua && !v.he_thong ? `<button type="button" class="btn btn--sm btn--ghost" data-nsv-trang-thai="${esc(v.id)}">${v.dang_dung ? "Ngừng dùng" : "Dùng lại"}</button>` : "",
    sua && v.xoa_duoc ? `<button type="button" class="btn btn--sm btn--halt" data-nsv-xoa-vai="${esc(v.id)}">Xoá</button>` : "",
  ].join("");
  return `<div class="row nsv-dong">
    <span class="row__flag row__flag--${!v.dang_dung ? "plain" : v.toan_quyen ? "halt" : "auto"}"></span>
    <div class="row__main">
      <b>${esc(v.ten)}${v.he_thong ? ' <span class="pill">dựng sẵn</span>' : ""}${
        v.dang_dung ? "" : ' <span class="tag tag--plain">ngừng dùng</span>'}</b>
      <span class="row__sub">${esc(v.mo_ta || "—")}</span>
      <div class="nsv-vai"><span class="pill">${soQuyen}</span> <span class="pill">${v.so_nguoi} người</span>${
        nc ? ` <span class="pill pill--halt">${v.toan_quyen ? "mọi" : nc} quyền nhạy cảm</span>` : ""}</div>
    </div>
    <div class="row__side"><span class="row__nut">${nut}</span></div>
  </div>`;
}

function nsvFormVaiTro(v) {
  return `<form class="form nsv-form" data-nsv-form-vai="${v ? esc(v.id) : ""}">
    <label class="field"><span>Tên vai trò</span>
      <input name="ten" required maxlength="80" value="${esc(v ? v.ten : "")}" placeholder="Trưởng nhóm CSKH" autocomplete="off"></label>
    <label class="field"><span>Mô tả <em class="hint">để người sau hiểu vai trò này dành cho ai</em></span>
      <input name="mo_ta" maxlength="500" value="${esc(v ? v.mo_ta : "")}" autocomplete="off"></label>
    ${v && v.so_nguoi ? `<p class="panel__note">Lưu là ${v.so_nguoi} người đang mang vai trò này đổi quyền NGAY ở thao tác kế tiếp của họ.</p>` : ""}
    <div class="quyen">${nsvBangQuyen(v ? v.quyen : [])}</div>
    <div class="row__nut">
      <button type="submit" class="btn btn--sm btn--primary">Lưu vai trò</button>
      <button type="button" class="btn btn--sm btn--ghost" data-nsv-ngan-dong>Huỷ</button>
    </div>
  </form>`;
}

/* Xem quyền CHỈ ĐỌC — mọi vai trò, đặc biệt Quản trị (lấy quyền từ mã, không
   sửa được). Cùng bảng nhóm + tìm như khi sửa, các ô khoá. */
function nsvXemVaiTro(v) {
  return `<div class="nsv-ct">
    <p class="panel__note">${v.toan_quyen
      ? "Vai trò dựng sẵn <b>Quản trị</b> luôn có TOÀN BỘ quyền, lấy thẳng từ mã — quyền mới thêm ở bản sau cũng tự có. Muốn giới hạn ai đó thì tạo vai trò riêng thay vì gán Quản trị."
      : esc(v.mo_ta || "Chưa có mô tả.")}</p>
    <div class="quyen">${nsvBangQuyen(v.quyen, true)}</div>
  </div>`;
}

async function nsvVeVaiTro(el) {
  await nsvTaiDuLieu();
  el.querySelector("[data-nsv-tao-vai]").hidden = !nsvCo("nguoi_dung.sua");   // xem nsvVeNhanVien
  el.querySelector("[data-nsv-vai-ds]").innerHTML = nsv.vaiTro.map(nsvDongVaiTro).join("");
}

/* Ngừng dùng / dùng lại — nói SỐ NGƯỜI và QUYỀN bị ảnh hưởng, không hỏi "có
   chắc không": câu ấy không mang thông tin, người ta bấm OK theo phản xạ. */
async function nsvDoiTrangThaiVai(v) {
  const mang = nsv.nguoi.filter((n) => (n.vai_tro_id || []).includes(v.id))
    .map((n) => n.ho_ten || n.ten_dang_nhap);
  const d = await hoiHop({
    tieu_de: v.dang_dung ? `Ngừng dùng vai trò “${v.ten}”?` : `Dùng lại vai trò “${v.ten}”?`,
    phu: `${v.quyen.length} quyền · ${v.so_nguoi} người đang mang`,
    anh_huong: v.dang_dung
      ? [`${v.so_nguoi} người đang mang nó MẤT các quyền này ngay (trừ quyền vai trò khác của họ cũng cấp).`,
         "Không gán mới được cho tới khi dùng lại.",
         "Vai trò vẫn nằm trong danh sách và lịch sử — dùng lại được."]
      : [`${v.so_nguoi} người đang mang nó có lại các quyền này ngay.`],
    canh_bao: mang.length ? { tieu_de: "Người bị ảnh hưởng:", muc: mang.slice(0, 8).concat(
      mang.length > 8 ? [`… và ${mang.length - 8} người khác`] : []) } : null,
    nut: v.dang_dung ? "Ngừng dùng" : "Dùng lại",
    nguy_hiem: !!v.dang_dung,
  });
  if (!d) return false;
  try {
    await api(`/vai-tro/${v.id}/trang-thai`, { method: "POST", body: JSON.stringify({ dang_dung: !v.dang_dung }) });
    toast(v.dang_dung ? "Đã ngừng dùng vai trò." : "Đã dùng lại vai trò.");
    return true;
  } catch (err) { toast(err.message, true); return false; }
}

/* Xoá hẳn — chỉ vai trò chưa từng được gán (máy chủ chặn phần còn lại). */
async function nsvXoaVaiTro(v) {
  const d = await hoiHop({
    tieu_de: `Xoá hẳn vai trò “${v.ten}”?`,
    anh_huong: ["Vai trò biến mất khỏi danh sách — không hoàn tác được.",
                "Chưa ai từng được gán vai trò này nên không mất dấu vết ai từng có quyền gì."],
    nut: "Xoá vai trò", nguy_hiem: true,
  });
  if (!d) return false;
  try {
    await api(`/vai-tro/${v.id}`, { method: "DELETE" });
    toast("Đã xoá vai trò.");
    return true;
  } catch (err) { toast(err.message, true); return false; }
}

GAN_TAB["ns-vai-tro"] = async (el) => {
  /* Ghi chú tách khỏi dòng tiêu đề (UX-12-05): nằm chung một dòng thì câu
     giải thích dài đẩy nút "Tạo vai trò" xuống hàng dưới, lệch khỏi tiêu đề. */
  el.innerHTML = `<section class="panel nsv-panel">
    <div class="nsv-dau">
      <h2 class="panel__head">Vai trò &amp; Quyền</h2>
      <button type="button" class="btn btn--sm btn--primary" data-nsv-tao-vai hidden>Tạo vai trò</button>
    </div>
    <p class="panel__note nsv-ghi">Quyền của một người = hợp quyền mọi vai trò ĐANG DÙNG họ mang.
      Sửa một vai trò là mọi người mang nó đổi theo ngay. Quyền tô đỏ là quyền nhạy cảm.</p>
    <div class="rows" data-nsv-vai-ds><p class="empty">Đang tải…</p></div>
  </section>${nsvKhungNgan()}`;
  const veLai = () => nsvVeVaiTro(el).catch((err) => toast(err.message, true));
  const theoId = (id) => nsv.vaiTro.find((x) => x.id === id);
  const ngan = el.querySelector("[data-nsv-ngan]");
  el.addEventListener("click", async (e) => {
    const tim = (k) => e.target.closest(`[${k}]`);
    if (tim("data-nsv-tao-vai")) {
      nsvMoNgan(el, "Tạo vai trò mới", nsvFormVaiTro(null));
    } else if (tim("data-nsv-xem-vai")) {
      const v = theoId(tim("data-nsv-xem-vai").dataset.nsvXemVai);
      nsvMoNgan(el, `Quyền của “${v.ten}”`, nsvXemVaiTro(v));
    } else if (tim("data-nsv-sua-vai")) {
      const v = theoId(tim("data-nsv-sua-vai").dataset.nsvSuaVai);
      nsvMoNgan(el, `Sửa vai trò “${v.ten}”`, nsvFormVaiTro(v));
    } else if (tim("data-nsv-trang-thai")) {
      if (await nsvDoiTrangThaiVai(theoId(tim("data-nsv-trang-thai").dataset.nsvTrangThai))) await veLai();
    } else if (tim("data-nsv-xoa-vai")) {
      if (await nsvXoaVaiTro(theoId(tim("data-nsv-xoa-vai").dataset.nsvXoaVai))) await veLai();
    }
  });
  el.addEventListener("submit", async (e) => {
    const f = e.target.closest("[data-nsv-form-vai]");
    if (!f) return;
    e.preventDefault();
    const id = f.dataset.nsvFormVai;
    const than = {
      ten: f.ten.value.trim(), mo_ta: f.mo_ta.value.trim(),
      quyen: $$('input[name="quyen"]:checked', f).map((i) => i.value),
    };
    try {
      await api(id ? `/vai-tro/${id}` : "/vai-tro",
                { method: id ? "PUT" : "POST", body: JSON.stringify(than) });
      toast(id ? "Đã lưu vai trò." : "Đã tạo vai trò.");
      nsvDongNgan(ngan);
      await veLai();
    } catch (err) { toast(err.message, true); }
  });
  el.addEventListener("tab:hien", () => { if (ngan.hidden) veLai(); });
  try { await nsvVeVaiTro(el); } catch (err) {
    el.querySelector("[data-nsv-vai-ds]").innerHTML = `<p class="empty">${esc(err.message)}</p>`;
  }
};

/* Lịch sử ở tab RIÊNG (UX-13-08): trước đây nằm dưới danh sách vai trò, nên
   muốn đọc lịch sử phải cuộn qua mọi vai trò — và tab Vai trò thì dài theo
   số vai trò. Lọc theo loại ở máy chủ, tìm theo tên ở máy khách. */
GAN_TAB["ns-lich-su"] = async (el) => {
  await nsvLichSuHaiCot(el);
};

/* ---------------- bắt đổi mật khẩu ở lần đăng nhập tới (UX-13-07) ---------------- */

/* kiemPhien() gọi khi /api/toi trả `phai_doi_mat_khau`. Dùng lại đúng hộp
 * Đổi mật khẩu (#congMk) — chỉ đổi lời và bỏ lối "Quay lại": quay lại là về
 * một dashboard mà máy chủ chặn mọi màn (403), trông như hệ thống hỏng.
 * Lối thoát duy nhất là đăng xuất. Chặn thật nằm ở máy chủ (main.py). */
function nsvBatDoiMatKhau() {
  const f = $("#mkform");
  if (!f) return;
  f.dataset.batBuoc = "1";
  f.querySelector(".cong__ten").textContent = "Đặt mật khẩu mới để tiếp tục";
  f.querySelector(".cong__phu").textContent = "Quản trị vừa đặt mật khẩu tạm cho tài khoản này. "
    + "Mật khẩu tạm là thứ người khác biết — đặt mật khẩu của riêng bạn trước khi dùng dashboard.";
  const nhan = f.mat_khau_cu && f.mat_khau_cu.closest("label").querySelector("span");
  if (nhan) nhan.textContent = "Mật khẩu tạm";
  $("#mkhuy").textContent = "Đăng xuất";
  $("#mkerr").textContent = "";
  $("#cong").classList.add("is-off");
  $("#congMk").classList.remove("is-off");
  f.mat_khau_cu.focus();
}
/* UX-LS-02/03: independent server-side history pages; no live role lookup is
 * required to render a deleted role's immutable event. */
function lsQuyenDoi(d) {
  const c = d.chi_tiet || {};
  const nv = d.loai === 'nguoi_dung.vai_tro';
  if (!nv && !d.loai.startsWith('vai_tro.')) return {them:[], bot:[], truoc:[], sau:[]};
  const ds = x => Array.isArray(x) ? x : [];
  const truoc = ds(c.truoc?.quyen);
  const sau = ds(c.sau?.quyen);
  return {
    them: ds((nv ? c.quyen_them : c.them) ?? sau.filter(q => !truoc.includes(q))),
    bot: ds((nv ? c.quyen_bot : c.bot) ?? truoc.filter(q => !sau.includes(q))),
    truoc, sau,
  };
}
function lsTenDoiTuong(d) {
  const c = d.chi_tiet || {};
  return c.ten || c.ten_dang_nhap || c.ten_moi || c.sau?.ten || c.truoc?.ten || d.ref_id || 'Đối tượng';
}
function lsMoQuyen(d) {
  const q = lsQuyenDoi(d), c = d.chi_tiet || {};
  if (!q.them.length && !q.bot.length) return;
  const trigger = document.activeElement;
  const dialog = document.createElement('dialog');
  dialog.className = 'ls-doi-quyen';
  dialog.setAttribute('aria-labelledby', 'lsQuyenTitle');
  const ds = a => a.length ? `<ul>${a.map(x => `<li>${esc(nsvNhanQuyen(x))}</li>`).join('')}</ul>` : '<p class="hint">Không có</p>';
  dialog.innerHTML = `<div class="ls-doi-quyen__dau">
      <h2 id="lsQuyenTitle">Chi tiết thay đổi quyền</h2>
      <button type="button" class="btn btn--sm btn--ghost ls-doi-quyen__x" data-ls-close aria-label="Đóng">✕</button>
    </div>
    <p class="ls-doi-quyen__meta">${esc(lsTenDoiTuong(d))} · ${esc(d.nguoi_lam || 'Hệ thống')} · ${esc(nsvNgay(d.luc))}</p>
    <div class="ls-doi-quyen__than">
      <div class="ls-hai-cot"><section><h3>Trước thay đổi</h3><p>${esc(c.truoc?.ten || lsTenDoiTuong(d))}</p>${Array.isArray(c.truoc) ? ds(c.truoc) : ds(q.truoc)}</section>
      <section><h3>Sau thay đổi</h3><p>${d.loai === 'vai_tro.xoa' ? 'Vai trò đã bị xóa' : esc(c.sau?.ten || lsTenDoiTuong(d))}</p>${Array.isArray(c.sau) ? ds(c.sau) : ds(q.sau)}</section></div>
      <div class="ls-hai-cot"><section><h3>Quyền được cấp (${q.them.length})</h3>${ds(q.them)}</section>
      <section><h3>Quyền bị thu hồi (${q.bot.length})</h3>${ds(q.bot)}</section></div>
    </div>
    <form method="dialog" class="ls-doi-quyen__chan"><button class="btn btn--sm btn--primary">Đóng</button></form>`;
  dialog.addEventListener('click', (e) => {
    if (e.target === dialog || e.target.closest('[data-ls-close]')) dialog.close();
  });
  dialog.addEventListener('close', () => { dialog.remove(); trigger?.focus(); }, {once:true});
  document.body.append(dialog);
  dialog.showModal();
}
async function nsvLichSuHaiCot(el) {
  if (!coQuyen('nguoi_dung.doc')) {
    el.innerHTML = '<p class="empty">Bạn không có quyền xem lịch sử nhân sự.</p>'; return;
  }
  if (!nsv.nhom.length) {
    try { nsv.nhom = (await api('/quyen')).nhom_hien_thi || []; }
    catch (e) { toast(`Không tải được nhãn quyền: ${e.message}`, true); }
  }
  const bo = Object.fromEntries(['nguoi_dung','vai_tro'].map(k => [k,{ cursors:[], next:null, seq:0, rows:[] }]));
  let activeMobTab = 'nguoi_dung';
  el.innerHTML = `<div class="ls-hai-cot" data-ls-tab="${activeMobTab}">
    <div class="tabs ls-subtabs" role="tablist" aria-label="Nhóm lịch sử nhân sự">
      <button type="button" class="tab is-on" role="tab" data-ls-subtab="nguoi_dung" aria-selected="true">Nhân viên</button>
      <button type="button" class="tab" role="tab" data-ls-subtab="vai_tro" aria-selected="false">Vai trò &amp; Quyền</button>
    </div>
    ${Object.keys(bo).map(k => `<section class="panel" data-ls-cot="${k}" data-ls-nhom="${k}">
    <h2 class="panel__head">${k === 'nguoi_dung' ? 'Lịch sử nhân viên' : 'Lịch sử vai trò và quyền hạn'}</h2>
    <form class="nsv-loc" data-ls-loc="${k}">
    <label class="field"><span>Tìm theo</span><select name="tim_theo">
      <option value="tat_ca">Tất cả</option>
      <option value="doi_tuong">${k === 'nguoi_dung' ? 'Tên nhân viên' : 'Tên vai trò'}</option>
      <option value="nguoi_thuc_hien">Người thực hiện</option>
    </select></label>
    <label class="field"><span>Từ khóa</span>
    <input type="search" name="q" maxlength="120" placeholder="${k === 'nguoi_dung' ? 'Họ tên hoặc tên đăng nhập' : 'Tên, kể cả vai trò đã xóa'}"></label>
    <button class="btn btn--sm btn--ghost">Lọc</button></form>
    <div class="rows ls-cuon" data-ls-rows="${k}" aria-live="polite"></div>
    <nav class="ls-trang" data-ls-pager="${k}" aria-label="Phân trang ${k === 'nguoi_dung' ? 'nhân viên' : 'vai trò'}"></nav>
    </section>`).join('')}</div>`;
  function chonSubtab(tab) {
    activeMobTab = tab === 'vai_tro' ? 'vai_tro' : 'nguoi_dung';
    const grid = el.querySelector('.ls-hai-cot');
    if (grid) grid.dataset.lsTab = activeMobTab;
    el.querySelectorAll('[data-ls-subtab]').forEach(b => {
      const on = b.dataset.lsSubtab === activeMobTab;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
  }
  async function tai(k) {
    const s = bo[k], seq = ++s.seq;
    const rows = el.querySelector(`[data-ls-rows="${k}"]`), pager = el.querySelector(`[data-ls-pager="${k}"]`);
    const form = el.querySelector(`[data-ls-loc="${k}"]`);
    const q = new URLSearchParams({loai:k, limit:'20', q:form.elements.q.value.trim(), tim_theo:form.elements.tim_theo.value});
    if (s.cursors.length) q.set('truoc',s.cursors.at(-1));
    rows.innerHTML = '<p class="empty">Đang tải…</p>'; pager.innerHTML = '';
    try {
      const d = await api('/nhan-su/lich-su?' + q);
      if (seq !== s.seq) return;
      s.rows = d.lich_su; s.next = d.next_cursor;
      rows.innerHTML = s.rows.length ? s.rows.map(d => {
        const z = lsQuyenDoi(d);
        const doiQuyen = z.them.length || z.bot.length;
        const tomTat = doiQuyen ? '' : nsvTomTatLichSu(d);
        const flag = z.bot.length || d.loai === 'vai_tro.xoa' || d.loai === 'auth.khoa_nguoi_dung' ? 'assist' : 'auto';
        return `<div class="row"><span class="row__flag row__flag--${flag}"></span><div class="row__main"><b>${esc(d.nhan)} · ${esc(lsTenDoiTuong(d))}</b>
          <span class="row__sub">${esc(d.nguoi_lam || 'Hệ thống')} · ${esc(nsvNgay(d.luc))}</span>
          ${tomTat ? `<div class="nsv-doi">${tomTat}</div>` : ''}
          ${doiQuyen ? `<span class="row__sub">Cấp ${z.them.length} quyền · Thu hồi ${z.bot.length} quyền</span>
          <div><button type="button" class="btn btn--sm btn--ghost" data-ls-detail="${esc(d.id)}" data-ls-kind="${k}">Xem chi tiết quyền</button></div>` : ''}
          </div></div>`;
      }).join('') : '<p class="empty">Không có lịch sử phù hợp.</p>';
      pager.innerHTML = `<button class="btn btn--sm btn--ghost" data-ls-prev="${k}" ${s.cursors.length ? '' : 'disabled'}>Trước</button>
        <span>Trang ${s.cursors.length+1}</span><button class="btn btn--sm btn--ghost" data-ls-next="${k}" ${s.next ? '' : 'disabled'}>Sau</button>`;
    } catch(e) {
      if (seq === s.seq) rows.innerHTML = `<p class="empty" role="alert">Không tải được lịch sử: ${esc(e.message)}</p><button class="btn btn--sm btn--ghost" data-ls-retry="${k}">Thử lại</button>`;
    }
  }
  el.addEventListener('submit',e => {
    const f = e.target.closest('[data-ls-loc]'); if (!f) return;
    e.preventDefault(); bo[f.dataset.lsLoc].cursors = []; tai(f.dataset.lsLoc);
  });
  el.addEventListener('change', e => {
    if (e.target.name !== 'tim_theo') return;
    const f = e.target.closest('[data-ls-loc]'); if (!f) return;
    bo[f.dataset.lsLoc].cursors = []; tai(f.dataset.lsLoc);
  });
  el.addEventListener('click',e => {
    const b = e.target.closest('button'); if (!b || b.disabled) return;
    if (b.dataset.lsSubtab) { chonSubtab(b.dataset.lsSubtab); return; }
    if (b.dataset.lsDetail) { const d = bo[b.dataset.lsKind].rows.find(x => String(x.id) === b.dataset.lsDetail); if (d) lsMoQuyen(d); }
    if (b.dataset.lsNext) { const k=b.dataset.lsNext; if (bo[k].next) { bo[k].cursors.push(bo[k].next); tai(k); } }
    if (b.dataset.lsPrev) { const k=b.dataset.lsPrev; bo[k].cursors.pop(); tai(k); }
    if (b.dataset.lsRetry) tai(b.dataset.lsRetry);
  });
  await Promise.all(Object.keys(bo).map(tai));
}
/* ================= CÔNG VIỆC (phiếu việc mục 14) =================
 *
 * Ba tệp, một màn (mỗi tệp một phần, để không tệp nào vượt 1000 dòng):
 *
 *   25-cong-viec.js        danh sách: dòng việc, bộ lọc nhanh có số đếm,
 *                          dải cảnh báo quá hạn, gắn tab, khối Tổng quan ca.
 *   25b-cong-viec-chi-tiet.js  ngăn chi tiết bên phải (điện thoại: tấm phủ
 *                          toàn màn): hành động theo trạng thái, hoàn thành
 *                          nhanh, chọn người nhận kèm ca/tải, lịch sử có lọc.
 *   25c-cong-viec-tao.js   ngăn "Việc mới": liên kết dạng thẻ, gợi ý mã đơn
 *                          theo khách, mô tả trích tin khách gần nhất.
 *
 * Một điểm gắn vào khung tab (01b-dieu-huong.js `ganKhe`):
 *   GAN_TAB["cv-danh-sach"]     Danh sách công việc.
 *
 * Danh sách cũ (08-tai-khoan.js) vẫn nằm trong `.tab__goc`: mô-đun này hỏng
 * thì ganKhe trả nó lại — màn không trắng. Hộp xác nhận kết quả ĐƠN (đối
 * soát ERPNext) dùng lại nguyên `cvMoKetQua` của tệp ấy, không chép lại:
 * hai bản luồng đối soát là hai chỗ để một chốt an toàn lệch nhau.
 *
 * MỌI NÚT Ở ĐÂY ĐỀU CÓ CHỐT Ở MÁY CHỦ (agent/api/cong_viec.py). Ẩn nút theo
 * quyền chỉ để màn hình không mời một 403 mỗi lần bấm.
 */
window.GAN_TAB = window.GAN_TAB || {};

const cvx = {
  el: null, ds: [], dm: null, moId: null, chiTiet: null,
  loc: {
    nhom_viec: "", trang_thai: "can_xu_ly", uu_tien: "", q: "",
    cua_toi: false, chua_phan_cong: false, nguoi_nhan: "", qua_han: false
  },
  dem: null, demNhom: null, tong: 0, quaHan: 0,
  // Việc mở từ chuông mà bộ lọc đang chọn giấu đi (UX-19-01) — ghim lên đầu.
  ghim: null,
  dsNguoiLoc: null, dangTai: false,
};

function cvxCo(q) { return !!(state.toiQuyen && state.toiQuyen.has(q)); }

function cvxNgay(iso) {
  return iso ? new Date(iso).toLocaleString("vi-VN", {
    day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"
  }) : "—";
}

/* Hạn "ngày X" là HẾT ngày X theo giờ máy người dùng (cùng luật màn cũ). */
function cvxHan(ngay) { return ngay ? new Date(ngay + "T23:59:59").toISOString() : null; }

function cvxNhan(ma, ds) {
  const x = (ds || []).find((t) => t.ma === ma);
  return x ? x.nhan : ma;
}

/* Cờ màu theo TÌNH TRẠNG THẬT: quá hạn đỏ dù đang "Đang thực hiện". */
function cvxCo_mau(v) {
  if (v.qua_han) return "halt";
  if (v.trang_thai === "xong") return "auto";
  if (v.trang_thai === "huy") return "spend";
  if (v.chua_phan_cong || v.uu_tien === "gap" || v.uu_tien === "cao") return "assist";
  return "auto";
}

/* Nhãn trạng thái NGẮN cho thẻ (UX-14-01). Quá hạn thắng mọi trạng thái mở:
   "Đang làm" mà quá hạn hai ngày thì điều cần thấy là quá hạn. */
function cvxTrangThai(v) {
  if (v.qua_han) return `<span class="cvx-tt cvx-tt--qua">Quá hạn</span>`;
  const nhan = { moi: "Chờ xử lý", dang_lam: "Đang làm", xong: "Hoàn thành", huy: "Đã hủy" };
  return `<span class="cvx-tt cvx-tt--${esc(v.trang_thai)}">${esc(nhan[v.trang_thai] || v.nhan_trang_thai)}</span>`;
}

function cvxUuTienTag(v) {
  const cap = v.uu_tien_hien_thi || ((v.uu_tien === "gap" || v.uu_tien === "cao") ? "gap" : "thuong");
  if (cap !== "gap") return "";
  return `<span class="cvx-ut cvx-ut--gap">${esc(v.nhan_uu_tien || "Khẩn cấp")}</span>`;
}

function cvxNhomTag(v) {
  if (v.du_lieu_cu || v.nhom_viec === "du_lieu_cu") {
    return `<span class="pill pill--warn">Dữ liệu cũ</span>`;
  }
  if (v.nhom_viec === "don_hang") return `<span class="pill">Đơn hàng</span>`;
  return `<span class="pill">CSKH</span>`;
}

/* Chữ cái đầu của tên — avatar chữ, không ảnh (dashboard không giữ ảnh nhân viên). */
function cvxChuDau(ten) {
  const p = String(ten || "?").trim().split(/\s+/);
  return ((p.length > 1 ? p[p.length - 2][0] : "") + (p[p.length - 1][0] || "?")).toUpperCase();
}

function cvxNguoiPhuTrach(v) {
  if (v.chua_phan_cong) {
    return `<span class="cvx-nguoi cvx-nguoi--trong">${esc((cvx.dm && cvx.dm.nhan_chua_phan_cong) || "Chưa phân công")}</span>`;
  }
  if (!v.nguoi_nhan_ten) return `<span class="cvx-nguoi cvx-nguoi--trong">Không có người nhận</span>`;
  return `<span class="cvx-nguoi"><span class="cvx-avatar" aria-hidden="true">${esc(cvxChuDau(v.nguoi_nhan_ten))}</span>${esc(v.nguoi_nhan_ten)}</span>`;
}

/* "Quá hạn 2 ngày", không "Quá hạn 24-11": `clock()` đổi sang ngày tháng sau
   một ngày, và "quá hạn 24-11" đọc như một mã chứ không như một khoảng trễ. */
function cvxTre(iso) {
  const giay = Math.max(0, (Date.now() - new Date(iso)) / 1000);
  if (giay < 3600) return Math.max(1, Math.floor(giay / 60)) + " phút";
  if (giay < 86400) return Math.floor(giay / 3600) + " giờ";
  return Math.floor(giay / 86400) + " ngày";
}

/* Hạn đọc được: "trong 3 giờ", "quá hạn 2 ngày" — không phải ISO. */
function cvxHanChu(v) {
  if (!v.han) return `<span class="cvx-han cvx-han--khong">Không hạn</span>`;
  if (v.qua_han) return `<span class="cvx-han cvx-han--qua">Quá hạn ${esc(cvxTre(v.han))}</span>`;
  if (v.trang_thai === "xong" || v.trang_thai === "huy") {
    return `<span class="cvx-han">Hạn ${esc(cvxNgay(v.han))}</span>`;
  }
  const gap = new Date(v.han) - Date.now() < 86400000;
  return `<span class="cvx-han${gap ? " cvx-han--gan" : ""}">Hạn ${esc(hanDoc(v.han))}</span>`;
}

function cvxDong(v, ghim = false) {
  const nhanDuoc = v.chua_phan_cong && cvxCo("cong_viec.sua");
  const ngu = [
    v.khach_ten ? "Khách: " + esc(v.khach_ten) : "",
    v.ma_don ? "Đơn " + esc(v.ma_don) : "",
    v.du_lieu_cu ? "Chưa gắn đối tượng" : "",
  ].filter(Boolean).join(" · ");
  return `<div class="row cvx-dong${cvx.moId === v.id ? " is-on" : ""}${ghim ? " cvx-dong--ghim" : ""}"
      data-cv="${esc(v.id)}" data-cvx-mo="${esc(v.id)}" role="button" tabindex="0"
      aria-label="${esc(v.tieu_de)} — mở chi tiết">
    <span class="row__flag row__flag--${cvxCo_mau(v)}"></span>
    <div class="cvx-dong__chinh">
      ${ghim ? `<span class="cvx-ghim">Mở từ thông báo — không khớp bộ lọc đang chọn</span>` : ""}
      <div class="cvx-dong__dau"><b class="cvx-dong__ten">${esc(v.tieu_de)}</b>${cvxNhomTag(v)}${cvxTrangThai(v)}${cvxUuTienTag(v)}</div>
      <div class="cvx-dong__meta">${cvxNguoiPhuTrach(v)}${cvxHanChu(v)}${ngu ? `<span class="cvx-dong__ngu">${ngu}</span>` : ""}</div>
    </div>
    <div class="row__side">
      ${nhanDuoc ? `<button type="button" class="btn btn--sm" data-cvx-nhan="${esc(v.id)}">Nhận</button>` : ""}
      <span class="cvx-dong__tao">tạo ${esc(clock(v.tao_luc))}</span>
    </div>
  </div>`;
}

/* ---------------- bộ lọc 2 hàng tinh giản (BA-CV-01) ---------------- */

const CVX_NHAN_TT = {
  can_xu_ly: "Cần xử lý",
  moi: "Chờ xử lý",
  dang_lam: "Đang thực hiện",
  xong: "Hoàn thành",
  huy: "Đã hủy",
  "": "Mọi trạng thái",
};

function cvxDemDieuKienPhu() {
  const l = cvx.loc;
  let so = 0;
  if (l.trang_thai !== "can_xu_ly") so++;
  if (l.cua_toi || l.chua_phan_cong || l.nguoi_nhan) so++;
  if (l.uu_tien) so++;
  if (l.qua_han) so++;
  if (l.nhom_viec === "du_lieu_cu") so++;
  return so;
}

function cvxDongBoFormLoc() {
  if (!cvx.el) return;
  const l = cvx.loc;
  const tim = $("#cvxTim", cvx.el);
  if (tim && document.activeElement !== tim) tim.value = l.q || "";
  const tt = $("#cvxLocTrangThai", cvx.el);
  if (tt) tt.value = l.trang_thai;
  const ut = $("#cvxUuTien", cvx.el);
  if (ut) ut.value = l.uu_tien || "";
  const pt = $("#cvxLocPhuTrach", cvx.el);
  if (pt) {
    pt.value = l.cua_toi ? "cua_toi"
      : l.chua_phan_cong ? "chua_phan_cong"
      : l.nguoi_nhan ? `nv:${l.nguoi_nhan}` : "";
  }
  const qh = $("#cvxLocQuaHan", cvx.el);
  if (qh) qh.checked = Boolean(l.qua_han);
  const cu = $("#cvxLocDuLieuCu", cvx.el);
  if (cu) cu.checked = l.nhom_viec === "du_lieu_cu";
  const nhanCu = $("#cvxNhanDuLieuCu", cvx.el);
  if (nhanCu) {
    const soCu = cvx.demNhom && cvx.demNhom.du_lieu_cu;
    nhanCu.textContent = soCu ? `Chỉ xem dữ liệu cũ (${soCu})` : "Chỉ xem dữ liệu cũ (chưa gắn đối tượng)";
  }
  const soPhu = cvxDemDieuKienPhu();
  const demEl = $("#cvxLocDem", cvx.el);
  const nutLoc = $("#cvxBtnLoc", cvx.el);
  const nutXoa = $("#cvxXoaLoc", cvx.el);
  if (demEl) { demEl.hidden = !soPhu; demEl.textContent = String(soPhu); }
  if (nutLoc) nutLoc.classList.toggle("is-on", soPhu > 0);
  if (nutXoa) nutXoa.hidden = !(soPhu > 0 || l.nhom_viec || l.q);
}

function cvxDongDropdownLoc() {
  if (!cvx.el) return;
  const kh = $("#cvxLocKhung", cvx.el);
  const nut = $("#cvxBtnLoc", cvx.el);
  if (kh) kh.hidden = true;
  if (nut) nut.setAttribute("aria-expanded", "false");
}

async function cvxNapNguoiPhuTrachLoc() {
  if (!cvxCo("cong_viec.giao") || cvx.dsNguoiLoc || !cvx.el) return;
  try {
    const d = await api("/cong-viec/nguoi-nhan-duoc");
    cvx.dsNguoiLoc = d.nguoi || [];
    const pt = $("#cvxLocPhuTrach", cvx.el);
    if (pt && cvx.dsNguoiLoc.length) {
      const nhom = document.createElement("optgroup");
      nhom.label = "Theo nhân viên";
      for (const n of cvx.dsNguoiLoc) {
        const op = document.createElement("option");
        op.value = `nv:${n.id}`;
        op.textContent = n.ten;
        nhom.appendChild(op);
      }
      pt.appendChild(nhom);
      cvxDongBoFormLoc();
    }
  } catch { /* giữ 3 lựa chọn cơ bản nếu lỗi mạng tạm thời */ }
}

function cvxXoaLoc() {
  cvx.loc = {
    nhom_viec: "", trang_thai: "can_xu_ly", uu_tien: "", q: "",
    cua_toi: false, chua_phan_cong: false, nguoi_nhan: "", qua_han: false
  };
  cvxDongBoFormLoc();
}

function cvxVeNhom() {
  const o = cvx.el && $("#cvxNhom", cvx.el);
  if (!o) return;
  const dn = cvx.demNhom || {};
  const muc = [
    ["", "Tất cả", dn.tat_ca],
    ["cskh", "CSKH", dn.cskh],
    ["don_hang", "Đơn hàng", dn.don_hang],
  ];
  o.innerHTML = muc.map(([ma, nhan, so]) => {
    const bat = (cvx.loc.nhom_viec || "") === ma;
    return `<button type="button" class="chip cvx-chip${bat ? " is-on" : ""}" data-cvx-nhom="${esc(ma)}"
      aria-pressed="${bat}">${esc(nhan)}${so != null ? ` <span class="cvx-chip__so">${so}</span>` : ""}</button>`;
  }).join("");
}

function cvxVeTomTat() {
  const o = cvx.el && $("#cvxTomTat", cvx.el);
  if (!o) return;
  const l = cvx.loc;
  const dk = [];
  if (l.nhom_viec === "cskh") dk.push("CSKH");
  else if (l.nhom_viec === "don_hang") dk.push("Đơn hàng");
  else if (l.nhom_viec === "du_lieu_cu") dk.push("Dữ liệu cũ");
  dk.push(CVX_NHAN_TT[l.trang_thai] || l.trang_thai || "Mọi trạng thái");
  if (l.cua_toi) dk.push("Việc của tôi");
  else if (l.chua_phan_cong) dk.push("Chưa phân công");
  else if (l.nguoi_nhan) {
    const nv = (cvx.dsNguoiLoc || []).find((x) => String(x.id) === String(l.nguoi_nhan));
    dk.push(nv ? `Phụ trách: ${nv.ten}` : "Theo người phụ trách");
  }
  if (l.uu_tien) dk.push(l.uu_tien === "gap" ? "Khẩn cấp" : "Bình thường");
  if (l.qua_han) dk.push("Đã quá hạn");
  if (l.q) dk.push(`Tìm “${l.q}”`);
  const hien = cvx.ds.length;
  const tong = cvx.tong;
  o.innerHTML = `<b>${tong}</b> việc${hien < tong ? ` (hiện ${hien})` : ""} · ${dk.map(esc).join(" · ")}`;
}

/* Cảnh báo quá hạn nhất quán với phạm vi bộ lọc đang chọn: nói rõ con số thuộc
   bộ lọc hiện tại hay nằm ngoài bộ lọc để không mâu thuẫn giữa 2 phạm vi. */
function cvxVeCanhBao() {
  const o = cvx.el && $("#cvxCanhBao", cvx.el);
  if (!o) return;
  const l = cvx.loc;
  if (l.qua_han) { o.hidden = true; o.innerHTML = ""; return; }
  const toanBo = cvx.quaHan || 0;
  const trongLoc = cvx.dem && cvx.dem.qua_han != null ? cvx.dem.qua_han : toanBo;
  const trangThaiDong = l.trang_thai === "xong" || l.trang_thai === "huy";
  const coThuHep = Boolean(l.nhom_viec || l.q || l.cua_toi || l.chua_phan_cong || l.nguoi_nhan || l.uu_tien);
  if (!coThuHep) {
    const n = toanBo || trongLoc;
    o.hidden = !n;
    if (!n) { o.innerHTML = ""; return; }
    o.innerHTML = trangThaiDong
      ? `<span class="cvx-canh-bao__chu">Còn <b>${n} việc đang mở đã quá hạn</b> (ngoài trạng thái đang lọc).</span>
         <button type="button" class="btn btn--sm btn--halt" data-cvx-xem-qua-han="toan_bo">Xem việc quá hạn</button>`
      : `<span class="cvx-canh-bao__chu"><b>${n} việc đã quá hạn</b> trong phạm vi của bạn — cần ưu tiên xử lý hoặc cập nhật hạn.</span>
         <button type="button" class="btn btn--sm btn--halt" data-cvx-xem-qua-han="trong_loc">Lọc quá hạn</button>`;
    return;
  }
  if (trongLoc > 0) {
    const phu = toanBo > trongLoc ? ` (ngoài bộ lọc còn ${toanBo - trongLoc} việc quá hạn khác)` : "";
    const moTa = trangThaiDong
      ? `<b>${trongLoc} việc đang mở đã quá hạn</b> thuộc bộ lọc hiện tại${esc(phu)} (ngoài trạng thái đã đóng).`
      : `<b>${trongLoc} việc đã quá hạn</b> khớp bộ lọc hiện tại${esc(phu)}.`;
    o.hidden = false;
    o.innerHTML = `<span class="cvx-canh-bao__chu">${moTa}</span>
      <button type="button" class="btn btn--sm btn--halt" data-cvx-xem-qua-han="trong_loc">Lọc quá hạn</button>`;
  } else if (toanBo > 0) {
    o.hidden = false;
    o.innerHTML = `<span class="cvx-canh-bao__chu"><b>0 việc quá hạn</b> khớp bộ lọc đang chọn · còn <b>${toanBo} việc quá hạn</b> ngoài bộ lọc này.</span>
      <button type="button" class="btn btn--sm btn--ghost" data-cvx-xem-qua-han="toan_bo">Xem tất cả quá hạn</button>`;
  } else {
    o.hidden = true;
    o.innerHTML = "";
  }
}

/* ---------------- tải ---------------- */

async function cvxTaiDs() {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(cvx.loc)) {
    if (v === true) q.set(k, "true");
    else if (v) q.set(k, v);
  }
  const d = await api(`/cong-viec?${q}`);
  cvx.dm = {
    trang_thai: d.trang_thai, uu_tien: d.uu_tien_don_gian || d.uu_tien, nguon: d.nguon,
    nhom_viec: d.nhom_viec, nhan_chua_phan_cong: d.nhan_chua_phan_cong
  };
  cvx.ds = d.cong_viec;
  cvx.dem = d.dem || null;
  cvx.demNhom = d.dem_nhom || null;
  cvx.tong = d.tong != null ? d.tong : d.cong_viec.length;
  /* Việc ghim đã hiện trong danh sách (người ta đổi bộ lọc) thì thôi ghim. */
  if (cvx.ghim && cvx.ds.some((x) => x.id === cvx.ghim.id)) cvx.ghim = null;
  /* Hộp xác nhận kết quả ĐƠN của 08-tai-khoan.js tìm việc trong
     `congViec.ds` — giữ cùng danh sách để nó mở được từ màn này. */
  congViec.ds = d.cong_viec;
  congViec.trangThai = d.trang_thai;
  congViec.uuTien = d.uu_tien;
}

async function cvxTaiDem() {
  if (!cvxCo("cong_viec.doc")) return null;
  try {
    const t = await api("/cong-viec/tong-quan");
    const canXuLy = (t.dem.can_xu_ly != null ? t.dem.can_xu_ly : (t.dem.cho_xu_ly + t.dem.dang_thuc_hien)) || 0;
    if (typeof dongBoDemCongViec === "function") dongBoDemCongViec(canXuLy);
    else $("#c-congviec").textContent = canXuLy || "";
    cvx.quaHan = t.dem.qua_han || 0;
    return t;
  } catch (e) { console.warn("Không tải được tổng quan công việc", e); return null; }
}

/* `ep` = vừa thao tác trong ngăn chi tiết, PHẢI vẽ lại ngăn dù focus đang ở
   trong đó (nút vừa bấm giữ focus — bỏ qua là toast "Đã giao" hiện ra mà
   ngăn vẫn ghi người cũ). */
async function cvxLamMoi(ep = false) {
  if (!cvx.el || cvx.dangTai || !cvxCo("cong_viec.doc")) return;
  cvx.dangTai = true;
  try {
    await Promise.all([cvxTaiDs(), cvxTaiDem()]);
    cvxVeDs();
    /* Không vẽ lại ngăn chi tiết khi người ta đang GÕ trong đó: vẽ lại là
       mất chỗ con trỏ, và vòng 20 giây sẽ cắt ngang câu kết quả đang viết. */
    const o = document.activeElement;
    const dangGo = o && o.matches && o.matches("#cvxCt input, #cvxCt textarea, #cvxCt select");
    if (cvx.moId && (ep || !dangGo)) await cvxTaiChiTiet(cvx.moId, false);
  } catch (e) {
    $("#cvxDs", cvx.el).innerHTML = `<p class="empty">Không tải được công việc: ${esc(e.message)}</p>`;
  } finally { cvx.dangTai = false; }
}

function cvxVeDs() {
  const o = $("#cvxDs", cvx.el);
  const ghim = cvx.ghim ? cvxDong(cvx.ghim, true) : "";
  const coLoc = cvxDemDieuKienPhu() > 0 || cvx.loc.nhom_viec || cvx.loc.q;
  o.innerHTML = ghim + (cvx.ds.length ? cvx.ds.map((v) => cvxDong(v)).join("")
    : `<div class="empty">Không có việc nào khớp bộ lọc này.${coLoc
      ? ` <button type="button" class="btn btn--sm btn--ghost" data-cvx-xoa-loc>Về mặc định</button>` : ""}</div>`);
  cvxVeNhom();
  cvxDongBoFormLoc();
  cvxVeTomTat();
  cvxVeCanhBao();
}

/* Mở ngữ cảnh của việc (mục 14.8). */
function cvxDiToiDon(ma) {
  state.orderFilter = "all";
  doiMan("donhang");
  if (!ma) return;
  setTimeout(() => {
    const dong = [...$$("#orders > *")].find((x) => x.textContent.includes(ma));
    if (dong) {
      dong.scrollIntoView({ behavior: "smooth", block: "center" }); dong.classList.add("is-chuong");
      setTimeout(() => dong.classList.remove("is-chuong"), 2400);
    }
  }, 900);
}

function cvxBatSuKienLienKet(o) {
  o.addEventListener("click", (e) => {
    const ht = e.target.closest("[data-cvx-ht]");
    if (ht) {
      if (typeof cvxDongNgan === "function") cvxDongNgan({ lichSu: "none" });
      state.openConv = ht.dataset.cvxHt;
      state.mobileViewingChat = true;
      state.cuonToiChiTiet = true;
      doiMan("hoithoai");
      return;
    }
    const kh = e.target.closest("[data-cvx-kh]");
    if (kh) {
      if (typeof cvxDongNgan === "function") cvxDongNgan({ lichSu: "none" });
      openCustomer(kh.dataset.cvxKh);
      return;
    }
    const don = e.target.closest("[data-cvx-don]");
    if (don) {
      if (typeof cvxDongNgan === "function") cvxDongNgan({ lichSu: "none" });
      cvxDiToiDon(don.dataset.cvxDon);
    }
  });
}

/* ---------------- gắn: Danh sách công việc ---------------- */

GAN_TAB["cv-danh-sach"] = (el) => {
  cvx.el = el;
  cvx.dsNguoiLoc = null;
  if (!cvxCo("cong_viec.doc")) {
    el.innerHTML = '<section class="panel"><p class="empty">Bạn không có quyền xem công việc.</p></section>';
    return;
  }
  const opt = (ds) => ds.map(([v, n]) => `<option value="${v}">${n}</option>`).join("");
  el.innerHTML = `
    <div class="cvx-bo">
      <section class="panel cvx-khung">
        <h2 class="panel__head cvx-khung__dau">Công việc
          <span class="panel__note" id="cvxTomTat" aria-live="polite">theo dõi CSKH và xử lý Đơn hàng phát sinh</span>
          ${cvxCo("cong_viec.sua") ? '<button type="button" class="btn btn--sm btn--primary" id="cvxThem">+ Tạo việc</button>' : ""}</h2>
        <div class="cvx-canh-bao" id="cvxCanhBao" role="status" hidden></div>
        <div class="cvx-nhanh" id="cvxNhom" role="group" aria-label="Nhóm công việc"></div>
        <div class="filterbar cvx__loc" id="cvxThanhLoc" role="group" aria-label="Tìm kiếm và bộ lọc công việc">
          <input type="search" id="cvxTim" class="cvx__tim" placeholder="Tìm tiêu đề, khách, mã đơn…" maxlength="100" aria-label="Tìm công việc">
          <div class="cvx-loc-wrap" id="cvxLocWrap">
            <button type="button" class="btn btn--sm nhan-loc__nut" id="cvxBtnLoc" aria-expanded="false" aria-controls="cvxLocKhung">
              <span>Bộ lọc</span>
              <span class="nhan-loc__dem" id="cvxLocDem" hidden>0</span>
              <span aria-hidden="true">▾</span>
            </button>
            <button type="button" class="btn btn--sm btn--ghost" id="cvxXoaLoc" data-cvx-xoa-loc hidden>Mặc định</button>
            <div class="nhan-loc__khung cvx-loc-khung" id="cvxLocKhung" role="region" aria-label="Bộ lọc công việc" hidden>
              <label class="field"><span>Trạng thái</span>
                <select id="cvxLocTrangThai">${opt([
                  ["can_xu_ly", "Cần xử lý (mặc định)"],
                  ["moi", "Chờ xử lý"],
                  ["dang_lam", "Đang thực hiện"],
                  ["xong", "Hoàn thành"],
                  ["huy", "Đã hủy"],
                  ["", "Mọi trạng thái"],
                ])}</select></label>
              <label class="field"><span>Người phụ trách</span>
                <select id="cvxLocPhuTrach">${opt([
                  ["", "Mọi người phụ trách"],
                  ["cua_toi", "Việc của tôi"],
                  ["chua_phan_cong", "Chưa phân công"],
                ])}</select></label>
              <label class="field"><span>Mức ưu tiên</span>
                <select id="cvxUuTien">${opt([
                  ["", "Mọi mức ưu tiên"],
                  ["gap", "Khẩn cấp"],
                  ["thuong", "Bình thường"],
                ])}</select></label>
              <label class="nhan-loc__muc"><input type="checkbox" id="cvxLocQuaHan"><span>Chỉ việc đã quá hạn</span></label>
              <label class="nhan-loc__muc"><input type="checkbox" id="cvxLocDuLieuCu"><span id="cvxNhanDuLieuCu">Chỉ xem dữ liệu cũ (chưa gắn đối tượng)</span></label>
              <div class="nhan-loc__chan">
                <button type="button" class="btn btn--sm btn--ghost" data-cvx-xoa-loc>Đặt lại mặc định</button>
                <button type="button" class="btn btn--sm btn--primary" data-cvx-dong-loc>Xong</button>
              </div>
            </div>
          </div>
        </div>
        <div id="cvxDs" class="rows"><p class="empty">Đang tải…</p></div>
      </section>
      <aside id="cvxCt" class="cvx-ngan" aria-label="Chi tiết công việc" hidden></aside>
    </div>`;

  $("#cvxThem", el)?.addEventListener("click", () => cvxTaoViec());
  let hoan = null;
  $("#cvxTim", el).addEventListener("input", (e) => {
    clearTimeout(hoan);
    hoan = setTimeout(() => { cvx.loc.q = e.target.value.trim(); cvxLamMoi(); }, 300);
  });
  $("#cvxLocTrangThai", el).addEventListener("change", (e) => {
    cvx.loc.trang_thai = e.target.value;
    cvxDongBoFormLoc();
    cvxLamMoi();
  });
  $("#cvxLocPhuTrach", el).addEventListener("change", (e) => {
    const v = e.target.value;
    cvx.loc.cua_toi = v === "cua_toi";
    cvx.loc.chua_phan_cong = v === "chua_phan_cong";
    cvx.loc.nguoi_nhan = v.startsWith("nv:") ? v.slice(3) : "";
    cvxDongBoFormLoc();
    cvxLamMoi();
  });
  $("#cvxUuTien", el).addEventListener("change", (e) => {
    cvx.loc.uu_tien = e.target.value;
    cvxDongBoFormLoc();
    cvxLamMoi();
  });
  $("#cvxLocQuaHan", el).addEventListener("change", (e) => {
    cvx.loc.qua_han = e.target.checked;
    cvxDongBoFormLoc();
    cvxLamMoi();
  });
  $("#cvxLocDuLieuCu", el).addEventListener("change", (e) => {
    cvx.loc.nhom_viec = e.target.checked ? "du_lieu_cu" : "";
    cvxVeNhom();
    cvxDongBoFormLoc();
    cvxLamMoi();
  });
  el.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#cvxLocKhung", el)?.hidden) {
      cvxDongDropdownLoc();
      $("#cvxBtnLoc", el)?.focus();
      return;
    }
    if ((e.key === "Enter" || e.key === " ") && e.target.matches && e.target.matches(".cvx-dong")) {
      e.preventDefault();
      cvxTaiChiTiet(e.target.dataset.cvxMo);
    }
  });
  el.addEventListener("click", async (e) => {
    if (e.target.closest("#cvxBtnLoc")) {
      const kh = $("#cvxLocKhung", el);
      const mo = kh.hidden;
      kh.hidden = !mo;
      $("#cvxBtnLoc", el).setAttribute("aria-expanded", String(mo));
      if (mo) cvxNapNguoiPhuTrachLoc();
      return;
    }
    if (e.target.closest("[data-cvx-dong-loc]")) {
      cvxDongDropdownLoc();
      return;
    }
    const nhom = e.target.closest("[data-cvx-nhom]");
    if (nhom) {
      cvx.loc.nhom_viec = nhom.dataset.cvxNhom;
      cvxVeNhom();
      cvxDongBoFormLoc();
      cvxLamMoi();
      return;
    }
    const xemQh = e.target.closest("[data-cvx-xem-qua-han]");
    if (xemQh) {
      if (xemQh.dataset.cvxXemQuaHan === "toan_bo") cvxXoaLoc();
      cvx.loc.qua_han = true;
      cvx.loc.trang_thai = "can_xu_ly";
      cvxVeNhom();
      cvxDongBoFormLoc();
      cvxLamMoi();
      return;
    }
    if (e.target.closest("[data-cvx-xoa-loc]")) {
      cvxXoaLoc();
      cvxDongDropdownLoc();
      cvxVeNhom();
      cvxLamMoi();
      return;
    }
    const nhan = e.target.closest("[data-cvx-nhan]");
    if (nhan) {
      await cvxPut(nhan.dataset.cvxNhan, { nguoi_nhan: state.toiId, trang_thai: "dang_lam" }, "Bạn đã nhận việc này.");
      return;
    }
    if (e.target.closest("#cvxCt") || e.target.closest("#cvxLocWrap")) return;
    const mo = e.target.closest("[data-cvx-mo]");
    if (mo) await cvxTaiChiTiet(mo.dataset.cvxMo);
  });
  cvxBatSuKienLienKet(el);
  cvxBatSuKienNgan(el);
  el.addEventListener("tab:hien", () => cvxLamMoi());
  cvxVeNhom();
  cvxDongBoFormLoc();
  cvxLamMoi();
};

document.addEventListener("click", (e) => {
  if (!cvx.el) return;
  const kh = $("#cvxLocKhung", cvx.el);
  if (kh && !kh.hidden && !e.target.closest("#cvxLocWrap")) cvxDongDropdownLoc();
});

window.cvxMoTheoLoc = (cheDo = "can_xu_ly") => {
  cvxXoaLoc();
  if (cheDo === "qua_han") cvx.loc.qua_han = true;
  else if (cheDo === "chua_phan_cong") cvx.loc.chua_phan_cong = true;
  else if (["can_xu_ly", "moi", "dang_lam", "xong", "huy", ""].includes(cheDo)) cvx.loc.trang_thai = cheDo;
  doiMan("cv-danh-sach");
  if (cvx.el) {
    cvxVeNhom();
    cvxDongBoFormLoc();
    cvxLamMoi();
  }
};

setInterval(() => {
  if (document.hidden) return;
  if (cvx.el && tabDangHien("cv-danh-sach")) cvxLamMoi();
}, 20000);
document.addEventListener("congviec:doi", () => { if (cvx.el) cvxLamMoi(); });

/* Chuông "việc" và mọi lối khác mở thẳng chi tiết một việc. Việc không nằm
 * trong bộ lọc đang chọn thì GHIM lên đầu danh sách kèm lý do (UX-19-01) —
 * không âm thầm xoá bộ lọc người ta vừa chọn, cũng không để chi tiết mở ra
 * cho một việc không thấy đâu trong danh sách. */
window.moCongViec = async (id) => {
  if (!cvxCo("cong_viec.doc")) return false;
  const chay = async () => {
    if (doiMan("cv-danh-sach") === false) return false;
    if (!cvx.el) return false;
    await cvxTaiChiTiet(id);
    if (cvx.moId !== id) return false;
    const dong = $(`#cvxDs [data-cv="${CSS.escape(id)}"]`, cvx.el);
    if (dong) {
      dong.scrollIntoView({ behavior: "smooth", block: "nearest" });
      dong.classList.add("is-chuong");
      setTimeout(() => dong.classList.remove("is-chuong"), 2400);
    }
    return true;
  };
  return typeof _chayDieuHuongGop === "function" ? await _chayDieuHuongGop(chay) : await chay();
};

/* Nút "+ Tạo công việc" trong hội thoại (03-hoi-thoai.js vẽ lại khung mỗi
 * nhịp, nên bắt ở document). Gắn sẵn hội thoại + khách (mục 14.3). */
document.addEventListener("click", (e) => {
  if (!e.target.closest("#btn-tao-viec-ht")) return;
  const c = state.convDangMo;
  if (!c) return;
  cvxTaoViec({ nhom_viec: "cskh", conversation_id: c.id, contact_id: c.contact_id, ten_khach: c.customer_name });
});
/* ---------------- Media khách gửi: dung lượng, hàng chờ tải, lượt dọn ----------------
 *
 * Gắn qua `GAN_TAB['ht-sao-luu-media']` (khe trong tab Sao lưu & Bảo trì).
 * Thời hạn giữ (`MEDIA_LUU_NGAY`) và trần dung lượng sửa ở ô `data-api-cac-nhom
 * ="media"` ngay dưới khung này — dùng chung bộ Lưu của 13-cau-hinh.js, không
 * dựng một ô sửa thứ hai để lệch nhau.
 *
 * "Dọn ngay" LUÔN xem trước: bấm lần đầu chỉ đếm, hộp xác nhận hiện đúng con
 * số sẽ xoá, rồi mới xoá thật. Một nút xoá dữ liệu khách chỉ cách một cú bấm
 * nhầm là nút người ta sẽ bấm nhầm.
 */

const MEDIA_TRANG_THAI = {
  cho: "Chờ tải", dang_tai: "Đang tải", da_tai: "Đã lưu", loi: "Hỏng sau nhiều lần thử",
  qua_lon: "Quá lớn — không tải", het_han: "Link hãng đã hết hạn", bo_qua: "Không có link / kiểu không cho phép",
  da_don: "Đã dọn theo thời hạn", mat_tep: "Mất tệp trên đĩa",
};
const MEDIA_LOAI = { image: "Ảnh", video: "Video", audio: "Âm thanh", application: "Tài liệu", text: "Văn bản" };

function mediaCo(n) {
  const b = Number(n || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 ** 2) return `${(b / 1024).toFixed(0)} KB`;
  if (b < 1024 ** 3) return `${(b / 1024 ** 2).toFixed(1)} MB`;
  return `${(b / 1024 ** 3).toFixed(2)} GB`;
}

function mediaVe(d, coSua) {
  const tt = d.trang_thai || {};
  const cho = (tt.cho || 0) + (tt.dang_tai || 0);
  const hong = (tt.loi || 0) + (tt.het_han || 0) + (tt.qua_lon || 0) + (tt.mat_tep || 0);
  const nhip = d.worker_luc ? `vòng tải đập lần cuối ${esc(clock(d.worker_luc))}${clock(d.worker_luc).match(/^\d/) ? " trước" : ""}`
    : "vòng tải CHƯA chạy lần nào trên máy chủ này";
  const lan = d.lan_don_cuoi;
  const dongLan = lan
    ? `${esc(new Date(lan.bat_dau).toLocaleString("vi-VN"))} (${lan.nguon === "thu_cong" ? `bấm tay bởi ${esc(lan.boi || "?")}` : "tự động"})
       — xoá ${lan.so_tep_xoa} tệp quá hạn, ${lan.so_mo_coi_xoa} tệp mồ côi, giải phóng <b>${mediaCo(lan.byte_giai_phong)}</b>${
       lan.so_dong_mat_tep ? `, <b>${lan.so_dong_mat_tep} dòng mất tệp</b>` : ""}${
       lan.xong_luc ? "" : " — <b>CHƯA chạy xong</b> (hỏng giữa chừng? xem Nhật ký: media.error)"}`
    : "chưa có lượt dọn nào";
  const loai = (d.theo_loai || []).map((r) =>
    `<span class="chip">${esc(MEDIA_LOAI[r.loai] || r.loai)} <span class="chip__so">${r.so_tep}</span> · ${mediaCo(r.so_byte)}</span>`).join(" ");
  const hongDs = (d.hong_gan_day || []).map((r) => `
    <div class="row"><span class="row__flag row__flag--${r.trang_thai === "het_han" || r.trang_thai === "qua_lon" ? "assist" : "halt"}"></span>
      <span class="row__body"><span class="row__title">${esc(MEDIA_TRANG_THAI[r.trang_thai] || r.trang_thai)} · ${esc(r.loai || "tệp")}</span>
        <span class="row__sub">${esc(r.ly_do || "—")} · ${esc(r.nguon || "không có link")} · thử ${esc(r.so_lan_thu)} lần</span></span>
      <span class="row__time">${esc(clock(r.luc))}</span></div>`).join("");
  return `
    <p class="row__sub">${nhip}. Giữ <b>${esc(d.thoi_han_ngay)} ngày</b> kể từ lần gửi gần nhất
      (${d.nguon_thoi_han === "csdl" ? "đặt trên dashboard" : "mặc định .env"}) · trần mỗi tệp <b>${esc(d.toi_da_mb)} MB</b>.</p>
    <div class="readout">
      <div class="readout__cell"><span class="readout__label">Media khách gửi</span>
        <span class="readout__value">${mediaCo(d.so_byte)}</span><span class="readout__unit">${d.so_tep} tệp</span></div>
      <div class="readout__cell"><span class="readout__label">Tệp nhân viên gửi</span>
        <span class="readout__value">${mediaCo(d.uploads.so_byte)}</span><span class="readout__unit">${d.uploads.so_tep} tệp</span></div>
      <div class="readout__cell"><span class="readout__label">Chống trùng tiết kiệm</span>
        <span class="readout__value">${mediaCo(d.trung_lap.byte_tiet_kiem)}</span><span class="readout__unit">${d.trung_lap.so_ban_khong_chep} bản không chép</span></div>
      <div class="readout__cell"><span class="readout__label">Đang chờ tải</span>
        <span class="readout__value">${cho}</span><span class="readout__unit">${hong} không giữ được</span></div>
    </div>
    ${loai ? `<p class="chips">${loai}</p>` : ""}
    <p class="row__sub"><b>Lượt dọn gần nhất:</b> ${dongLan}</p>
    ${d.so_mat_tep ? `<p class="row__sub row__sub--loi"><b>${d.so_mat_tep} tệp có trong CSDL nhưng không còn trên đĩa.</b>
      Vừa chuyển máy? Chép lại thư mục data/media từ bản sao lưu — dòng tự hết đánh dấu ở lượt dọn sau.</p>` : ""}
    ${hongDs ? `<h3 class="row__title">Không giữ được gần đây</h3><div class="rows">${hongDs}</div>` : ""}
    <div class="rowbtns">
      <button type="button" class="btn btn--sm" data-media="lam-moi">Làm mới</button>
      ${coSua ? `<button type="button" class="btn btn--sm btn--halt" data-media="don">Dọn ngay…</button>
        ${tt.loi ? `<button type="button" class="btn btn--sm" data-media="thu-lai">Thử tải lại ${tt.loi} tệp hỏng</button>` : ""}`
      : `<span class="row__sub">Cần quyền cau_hinh.sua để dọn.</span>`}
      <span class="row__sub" data-media-kq aria-live="polite"></span>
    </div>`;
}

async function ganMedia(goc, ctx) {
  const coSua = ctx.quyen.has("cau_hinh.sua");
  const kq = () => goc.querySelector("[data-media-kq]");
  const napLai = async () => {
    try {
      const d = await api("/media/tong-quan");
      goc.innerHTML = mediaVe(d, coSua);
    } catch (e) {
      goc.innerHTML = `<p class="empty">Không tải được số liệu media: ${esc(e.message)}</p>`;
    }
  };
  goc.addEventListener("click", async (e) => {
    const nut = e.target.closest("[data-media]");
    if (!nut) return;
    const viec = nut.dataset.media;
    if (viec === "lam-moi") { await napLai(); return; }
    nut.disabled = true;
    try {
      if (viec === "thu-lai") {
        const r = await api("/media/thu-lai", { method: "POST" });
        toast(`Đã đưa ${r.so_tep} tệp về hàng chờ tải.`);
      } else if (viec === "don") {
        if (kq()) kq().textContent = "Đang đếm…";
        const xem = await api("/media/don", { method: "POST", body: JSON.stringify({ xem_truoc: true }) });
        const tong = xem.so_tep_xoa + xem.so_mo_coi;
        if (!tong) {
          toast("Không có gì để dọn: chưa tệp nào quá hạn, không có tệp mồ côi.");
        } else {
          const ok = await hoiHop({
            tieu_de: `Xoá ${tong} tệp, giải phóng ${mediaCo(xem.byte_giai_phong)}?`,
            phu: `${xem.so_tep_xoa} tệp media không còn đính kèm nào trong ${xem.thoi_han_ngay} ngày gần đây, `
              + `${xem.so_mo_coi} tệp mồ côi (không dòng CSDL nào nhận, tệp tạm bỏ dở, tệp nhân viên của hội thoại đã xoá). `
              + "Không hoàn tác được. Ảnh sản phẩm và tài liệu công ty không bao giờ bị đụng.",
            nut: "Xoá", nguy_hiem: true,
          });
          if (ok) {
            const r = await api("/media/don", { method: "POST", body: JSON.stringify({ xem_truoc: false }) });
            toast(`Đã xoá ${r.so_tep_xoa + r.so_mo_coi} tệp, giải phóng ${mediaCo(r.byte_giai_phong)}`
              + (r.loi.length ? ` — ${r.loi.length} tệp KHÔNG xoá được, xem Nhật ký.` : "."), r.loi.length > 0);
          }
        }
      }
      await napLai();
    } catch (err) {
      toast(err.message, true);
      if (kq()) kq().textContent = "";
    } finally {
      nut.disabled = false;
    }
  });
  goc.addEventListener("tab:hien", napLai);
  await napLai();
}

window.GAN_TAB = window.GAN_TAB || {};
GAN_TAB["ht-sao-luu-media"] = (o, ctx) => { ganMedia(o, ctx); };
/* ================= CÔNG VIỆC — ngăn chi tiết (UX-14-05/06/07) =================
 *
 * Chi tiết mở ở NGĂN BÊN PHẢI cạnh danh sách (máy tính) hoặc tấm phủ TOÀN
 * MÀN (điện thoại, ≤1180px). Trước đây nó nằm DƯỚI cả danh sách: bấm "Chi
 * tiết" ở dòng đầu là trang cuộn mất danh sách, đóng lại là mất chỗ đang
 * đọc — đo được ở danh sách 40 việc.
 *
 * Hành động theo TRẠNG THÁI: một nút chính + menu "⋯" (cùng khuôn với thanh
 * hội thoại, 03b). Mười nút ngang nhau cắt chữ trên điện thoại và không nói
 * bước tiếp theo là gì.
 */

const cvxCt = {
  locLs: "",            // nhóm lịch sử đang lọc: "" = tất cả (MD-UX-14-06)
  ketQua: "",           // nháp ô hoàn thành nhanh — sống qua vòng làm mới
  chon: null,           // ô chọn người nhận đang mở: { ds, gia_tri, ghi_chu }
  quayVe: null,         // phần tử để trả focus khi đóng ngăn
};

/* ---------------- ngăn ---------------- */

function cvxNganHep() { return window.matchMedia("(max-width: 1180px)").matches; }

function cvxMoNgan() {
  const o = cvx.el && $("#cvxCt", cvx.el);
  if (!o) return;
  if (o.hidden) cvxCt.quayVe = document.activeElement;
  o.hidden = false;
  $(".cvx-bo", cvx.el)?.classList.add("is-ngan");
  /* Tấm phủ toàn màn: khoá cuộn trang phía sau, không thì vuốt trong tấm
     phủ cuộn luôn danh sách bên dưới. */
  document.body.classList.toggle("cvx-khoa-cuon", cvxNganHep());
}

function cvxDongNgan(tuyChon = {}) {
  cvx.detailSeq = (cvx.detailSeq || 0) + 1;
  const daMo = Boolean(cvx.moId);
  const o = cvx.el && $("#cvxCt", cvx.el);
  cvx.moId = null; cvx.chiTiet = null; cvxCt.chon = null; cvxCt.ketQua = ""; cvxCt.locLs = "";
  if (o) { o.hidden = true; o.innerHTML = ""; }
  if (cvx.el) {
    $(".cvx-bo", cvx.el)?.classList.remove("is-ngan");
    $$("#cvxDs .row", cvx.el).forEach((r) => r.classList.remove("is-on"));
  }
  document.body.classList.remove("cvx-khoa-cuon");
  const ve = cvxCt.quayVe;
  cvxCt.quayVe = null;
  if (ve && document.contains(ve)) ve.focus({ preventScroll: true });
  if (daMo && (!tuyChon || tuyChon.lichSu !== "none") && typeof _dongNganHoacQuayLai === "function") {
    _dongNganHoacQuayLai("#/congviec/cv-danh-sach");
  }
}

/* ---------------- tải ---------------- */

async function cvxTaiChiTiet(id, cuon = true, tuyChon = {}) {
  if (!id) return;
  const seq = (cvx.detailSeq = (cvx.detailSeq || 0) + 1);
  let d;
  try { d = await api(`/cong-viec/${encodeURIComponent(id)}`); }
  catch (e) {
    if (seq !== cvx.detailSeq) return;
    if (cvx.moId === id || cuon) {
      cvxDongNgan({ lichSu: "none" });
      if (typeof _dongBoUrl === "function") _dongBoUrl("replace");
    }
    if (e.ma === 404) toast("Việc này không còn hoặc bạn không có quyền xem.", true);
    else toast(e.message, true);
    return;
  }
  if (seq !== cvx.detailSeq || !tabDangHien("cv-danh-sach")) return;
  const doiViec = cvx.moId !== id;
  cvx.moId = id;
  cvx.chiTiet = d;
  if (doiViec) { cvxCt.chon = null; cvxCt.ketQua = ""; cvxCt.locLs = ""; }
  cvx.dm = cvx.dm || { trang_thai: d.trang_thai, uu_tien: d.uu_tien, nguon: d.nguon };
  /* Việc mở từ chuông có thể không nằm trong bộ lọc đang chọn: thêm vào
     `congViec.ds` để hộp xác nhận đơn vẫn tìm thấy nó, và ghim lên đầu
     danh sách (UX-19-01). */
  if (!congViec.ds.some((x) => x.id === id)) congViec.ds = congViec.ds.concat([d.cong_viec]);
  const trongDs = cvx.ds.some((x) => x.id === id);
  const ghimCu = cvx.ghim && cvx.ghim.id;
  cvx.ghim = trongDs ? null : d.cong_viec;
  if (cvx.ghim || ghimCu) cvxVeDs();
  cvxMoNgan();
  cvxVeChiTiet();
  $$("#cvxDs .row", cvx.el).forEach((r) => r.classList.toggle("is-on", r.dataset.cv === id));
  if (cuon) {
    const tieu = $("#cvxCtTen", cvx.el);
    if (tieu) tieu.focus({ preventScroll: true });
    if (!cvxNganHep()) $("#cvxCt", cvx.el).scrollIntoView({ behavior: "smooth", block: "nearest" });
    if ((!tuyChon || tuyChon.lichSu !== "none") && typeof _dongBoUrl === "function") _dongBoUrl("push");
  }
}

/* ---------------- hành động theo trạng thái ---------------- */

/* Một nút CHÍNH (bước tiếp theo hiển nhiên) + phần còn lại vào menu. Trả
   { chinh: [ma, nhan, lop] | null, them: [[ma, nhan, goi_y, nguy_hiem]], xongNhanh }. */
function cvxHanhDong(v) {
  const sua = cvxCo("cong_viec.sua");
  const giao = cvxCo("cong_viec.giao");
  const mo = v.trang_thai === "moi" || v.trang_thai === "dang_lam";
  const laCuaToi = v.nguoi_nhan && String(v.nguoi_nhan) === String(state.toiId || "");
  const xuLyDon = typeof cvLaXuLyDon === "function" && cvLaXuLyDon(v);
  const xacNhanDon = mo && xuLyDon && typeof cvDuocXacNhan === "function" && cvDuocXacNhan();
  const batDau = mo && v.trang_thai === "moi" && sua && (laCuaToi || giao) && !v.chua_phan_cong;
  const xongNhanh = mo && sua && !xuLyDon;
  let chinh = null;
  if (mo && v.chua_phan_cong && sua) chinh = ["nhan", "Nhận việc", "btn--primary"];
  else if (xacNhanDon) chinh = ["don", "Xác nhận kết quả đơn…", "btn--primary"];
  else if (batDau) chinh = ["bat-dau", "Bắt đầu làm", "btn--primary"];
  else if (xongNhanh) chinh = ["xong-nhanh", "Hoàn thành", "btn--go"];
  else if (!mo && sua && !xuLyDon) chinh = ["mo-lai", "Mở lại", ""];
  const them = [];
  const co = (ma) => chinh && chinh[0] === ma;
  if (batDau && !co("bat-dau")) them.push(["bat-dau", "Bắt đầu làm", "Chuyển sang Đang thực hiện"]);
  if (xongNhanh && !co("xong-nhanh")) them.push(["xong-nhanh", "Hoàn thành", "Ghi kết quả rồi đóng việc"]);
  if (mo && giao) them.push(["giao", v.nguoi_nhan ? "Đổi người phụ trách…" : "Chọn người phụ trách…",
    "Xem ai đang trong ca và tải công việc"]);
  if (sua) them.push(["sua", "Sửa thông tin…", "Tiêu đề, mô tả, ưu tiên, hạn"]);
  if (!mo && sua && !xuLyDon && !co("mo-lai")) them.push(["mo-lai", "Mở lại", "Đưa về Đang thực hiện"]);
  if (mo && sua) them.push(["huy", "Hủy việc…", "Cần ghi lý do; người liên quan được báo", true]);
  return { chinh, them, xongNhanh };
}

function cvxVeHanhDong(v) {
  const hd = cvxHanhDong(v);
  /* "Hoàn thành" là chính ô hoàn thành nhanh ngay dưới đầu ngăn — vẽ thêm
     một nút cùng tên ở đầu là hai nút chính cho một việc. */
  const chinh = hd.chinh && hd.chinh[0] !== "xong-nhanh"
    ? `<button type="button" class="btn btn--sm ${hd.chinh[2]}" data-cvx-lam="${hd.chinh[0]}">${esc(hd.chinh[1])}</button>` : "";
  const them = hd.them.length ? `<details class="hd-them cvx-them">
      <summary class="btn btn--sm btn--ghost" aria-label="Hành động khác" title="Hành động khác">⋯</summary>
      <div class="hd-them__menu" role="menu">${hd.them.map(([ma, nhan, goiY, nguy]) =>
    `<button type="button" class="hd-them__muc${nguy ? " cvx-them__nguy" : ""}" role="menuitem" data-cvx-lam="${ma}">
          <span class="hd-them__ten">${esc(nhan)}</span><span class="hd-them__goiy">${esc(goiY)}</span></button>`).join("")}</div>
    </details>` : "";
  return `${chinh}${them}`;
}

/* ---------------- chọn người nhận (MD-UX-14-05) ---------------- */

/* Tình trạng ca từ DỮ LIỆU THẬT (`/cong-viec/nguoi-nhan-duoc` đọc `ca_truc`
   và `ca_nghi`). Không suy đoán gì thêm: một nhãn đoán là một nhãn sai đúng
   lúc người điều phối tin nó. Đang nghỉ đứng trước mọi thứ khác — người có
   lịch nghỉ hôm nay mà hiện "Ngoài ca" là bị giao việc lúc vắng mặt. */
function cvxTinhCa(n) {
  if (n.dang_nghi) return { lop: "nghi", nhan: "Đang nghỉ" };
  if (n.trong_ca_that) return { lop: "trong", nhan: "Đang trong ca" };
  if (n.co_lich) return { lop: "ngoai", nhan: "Ngoài ca" };
  return { lop: "chua", nhan: "Chưa xếp ca" };
}

async function cvxNguoiNhan(congViecId) {
  /* Danh sách người nhận lấy từ /cong-viec/nguoi-nhan-duoc (chỉ cần
     `cong_viec.giao`), không từ /nguoi-dung (cần `nguoi_dung.doc`): người
     điều phối việc không nhất thiết quản lý nhân sự. */
  const q = congViecId ? `?cong_viec_id=${encodeURIComponent(congViecId)}` : "";
  const d = await api(`/cong-viec/nguoi-nhan-duoc${q}`);
  return d.nguoi;
}

/* Danh sách chọn người: mỗi người một thẻ radio với chấm ca, chữ ca, số việc
   mở/quá hạn. `dau` = các lựa chọn đặc biệt đặt trước ([value, nhan, phu]). */
function cvxVeDsNguoi(ten, ds, giaTri, dau = []) {
  const muc = dau.map(([val, nhan, phu]) => `<label class="cvx-ng${String(giaTri) === String(val) ? " is-on" : ""}">
      <input type="radio" name="${ten}" value="${esc(val)}"${String(giaTri) === String(val) ? " checked" : ""}>
      <span class="cvx-ng__ten">${esc(nhan)}</span>${phu ? `<span class="cvx-ng__phu">${esc(phu)}</span>` : ""}</label>`)
    .concat((ds || []).map((n) => {
      const ca = cvxTinhCa(n);
      const bat = String(giaTri) === String(n.id);
      return `<label class="cvx-ng${bat ? " is-on" : ""}${n.cung_kenh === false ? " cvx-ng--khac-kenh" : ""}">
        <input type="radio" name="${ten}" value="${esc(n.id)}"${bat ? " checked" : ""}>
        <span class="cvx-ng__ten"><span class="cvx-cham cvx-cham--${ca.lop}" aria-hidden="true"></span>${esc(n.ten)}</span>
        <span class="cvx-ng__phu">${ca.nhan}${n.san_sang === false ? " · tắt sẵn sàng" : ""}${n.cung_kenh === false ? " · KHÔNG thuộc kênh của việc" : ""}</span>
        <span class="cvx-ng__tai${n.so_qua_han ? " cvx-ng__tai--qua" : ""}">${n.so_mo} việc mở${n.so_qua_han ? ` · ${n.so_qua_han} quá hạn` : ""}</span>
      </label>`;
    }));
  return `<div class="cvx-ds-ng" role="radiogroup">${muc.join("")}</div>`;
}

function cvxVeChon(v) {
  const c = cvxCt.chon;
  if (!c) return "";
  const dau = v.nguoi_nhan ? [["", "Thu hồi — để Chưa phân công", "người đang giữ được báo"]] : [];
  return `<section class="cvx-muc cvx-muc--chon" aria-label="Chọn người nhận">
    <h3 class="cvx-muc__tieu">${v.nguoi_nhan ? "Chuyển cho người khác" : "Giao việc"}</h3>
    ${c.ds.length || dau.length ? cvxVeDsNguoi("cvx_nguoi", c.ds, c.gia_tri, dau)
      : '<p class="cvx-muc__trong">Chưa có nhân viên nào nhận được việc.</p>'}
    <label class="field"><span>Ghi chú bàn giao <em class="hint">không bắt buộc</em></span>
      <input name="cvx_ghi_chu" maxlength="500" placeholder="Đã gọi một lần, khách hẹn chiều" value="${esc(c.ghi_chu)}"></label>
    <div class="cvx-muc__nut">
      <button type="button" class="btn btn--sm btn--primary" data-cvx-chon-luu>${v.nguoi_nhan ? "Chuyển" : "Giao"}</button>
      <button type="button" class="btn btn--sm btn--ghost" data-cvx-chon-thoi>Thôi</button>
    </div>
  </section>`;
}

/* ---------------- vẽ ---------------- */

function cvxVeLienKet(v) {
  const the = [];
  if (v.conversation_id) {
    the.push(`<button type="button" class="cvx-lk" data-cvx-ht="${esc(v.conversation_id)}">
      <span class="cvx-lk__loai">Hội thoại</span><span class="cvx-lk__ten">Mở hội thoại gốc</span></button>`);
  }
  if (v.contact_id) {
    the.push(`<button type="button" class="cvx-lk" data-cvx-kh="${esc(v.contact_id)}">
      <span class="cvx-lk__loai">Khách hàng</span><span class="cvx-lk__ten">${esc(v.khach_ten || "Hồ sơ khách")}</span></button>`);
  }
  if (v.order_id) {
    const nhanDon = (typeof ORDER_LABEL !== "undefined" && ORDER_LABEL[v.order_trang_thai]) || v.order_trang_thai || "";
    the.push(`<button type="button" class="cvx-lk" data-cvx-don="${esc(v.ma_don || "")}">
      <span class="cvx-lk__loai">Đơn hàng</span><span class="cvx-lk__ten">${esc(v.ma_don || "")}${nhanDon ? ` · ${esc(nhanDon)}` : ""}</span></button>`);
  }
  return the.length ? `<div class="cvx-lk-ds">${the.join("")}</div>`
    : '<p class="cvx-muc__trong">Việc này không gắn hội thoại, khách hay đơn nào.</p>';
}

function cvxVeLichSu(d) {
  const ds = (d.lich_su || []).slice().reverse();   // mới nhất lên đầu
  const kho = Array.isArray(d.bien_dong_kho) ? d.bien_dong_kho : [];
  const dong = ds.map((l) => {
    const chiTiet = [
      l.tu_nguoi || l.den_nguoi ? `${esc(l.tu_nguoi || "—")} → ${esc(l.den_nguoi || "—")}` : "",
      l.tu_trang_thai || l.den_trang_thai ? `${esc(l.tu_trang_thai || "—")} → ${esc(l.den_trang_thai || "—")}` : "",
      l.ghi_chu ? esc(l.ghi_chu) : "",
    ].filter(Boolean).join(" · ");
    return `<li class="cvx__ls-dong cvx__ls-dong--${esc(l.nhom || "khac")}"><time>${esc(cvxNgay(l.tao_luc))}</time>
      <b>${esc(l.nhan_loai)}</b> <span class="cvx__ls-ai">${esc(l.nguoi)}</span>
      ${chiTiet ? `<span class="cvx__ls-ct">${chiTiet}</span>` : ""}</li>`;
  });
  for (const b of kho) {
    const thayDoi = Number(b.thay_doi || 0);
    const dau = thayDoi > 0 ? `+${thayDoi}` : String(thayDoi);
    dong.push(`<li class="cvx__ls-dong"><time>${esc(cvxNgay(b.luc))}</time>
      <b>Biến động kho (${esc(b.ma)})</b> <span class="cvx__ls-ai">${esc(dau)} · ${esc(b.ly_do || "")}</span>
      ${b.ghi_chu ? `<span class="cvx__ls-ct">${esc(b.ghi_chu)}</span>` : ""}</li>`);
  }
  return `<ol class="cvx__ls">${dong.length ? dong.join("") : '<li class="cvx-muc__trong">Chưa có hoạt động.</li>'}</ol>`;
}

function cvxVeChiTiet() {
  const o = cvx.el && $("#cvxCt", cvx.el);
  if (!o) return;
  const d = cvx.chiTiet;
  if (!d) { o.innerHTML = ""; return; }
  const v = d.cong_viec;
  const hd = cvxHanhDong(v);
  const tongQuan = [
    ["Nhóm nghiệp vụ", v.nhan_nhom_viec || (v.du_lieu_cu ? "Dữ liệu cũ" : "CSKH")],
    ["Người phụ trách", v.nguoi_nhan_ten || (v.chua_phan_cong ? "Chưa phân công" : "—")],
    ["Hạn", v.han ? cvxNgay(v.han) + (v.qua_han ? " — quá hạn" : "") : "Không có"],
    ["Ưu tiên", v.nhan_uu_tien || cvxNhan(v.uu_tien_hien_thi || v.uu_tien, d.uu_tien_don_gian || d.uu_tien)],
    ["Người tạo", v.nguoi_giao_ten || v.nhan_nguon],
    ["Tạo lúc", cvxNgay(v.tao_luc)],
    ["Cập nhật", cvxNgay(v.sua_luc)],
  ].concat(v.xong_luc ? [["Hoàn thành lúc", cvxNgay(v.xong_luc)]] : []);
  const ketQua = v.ket_qua || (v.ket_qua_xu_ly_don
    ? `${v.ket_qua_xu_ly_don}${v.ly_do_ket_qua ? " — " + v.ly_do_ket_qua : ""}` : "");
  const xong = hd.xongNhanh ? `<form class="cvx-muc cvx-xong" data-cvx-xong-form novalidate>
      <label class="field"><span>Kết quả xử lý <em class="hint">bắt buộc để hoàn thành</em></span>
        <textarea name="ket_qua" rows="2" maxlength="2000" required
          placeholder="Đã gọi, khách đồng ý nhận hàng chiều mai">${esc(cvxCt.ketQua || v.ket_qua || "")}</textarea></label>
      <div class="cvx-muc__nut">
        <button type="submit" class="btn btn--sm btn--go">Hoàn thành</button>
        <span class="cvx-xong__mau">Mẫu nhanh:
          <button type="button" class="chip" data-cvx-mau="Đã liên hệ khách, xử lý xong.">Đã xử lý xong</button>
          <button type="button" class="chip" data-cvx-mau="Khách không cần hỗ trợ thêm.">Khách không cần nữa</button>
        </span>
      </div>
      <p class="cvx-xong__loi" role="alert"></p>
    </form>` : "";
  o.innerHTML = `<div class="cvx-ngan__dau">
      <div class="cvx-ngan__hang">
        ${cvxNhomTag(v)}${cvxTrangThai(v)}${cvxUuTienTag(v)}${v.chua_phan_cong ? '<span class="cvx-tt cvx-tt--trong">Chưa phân công</span>' : ""}
        <button type="button" class="btn btn--sm btn--ghost cvx-ngan__dong" data-cvx-dong aria-label="Đóng chi tiết">✕</button>
      </div>
      <h2 class="cvx-ngan__ten" id="cvxCtTen" tabindex="-1">${esc(v.tieu_de)}</h2>
      <div class="cvx-ngan__hd hd">${cvxVeHanhDong(v)}</div>
    </div>
    <div class="cvx-ngan__than">
      ${cvxVeChon(v)}
      ${xong}
      <section class="cvx-muc"><h3 class="cvx-muc__tieu">Tổng quan</h3>
        <dl class="cvx-tq">${tongQuan.map(([n, g]) => `<div><dt>${esc(n)}</dt><dd>${esc(g)}</dd></div>`).join("")}</dl>
      </section>
      <section class="cvx-muc"><h3 class="cvx-muc__tieu">Nội dung</h3>
        <p class="cvx-noidung">${v.mo_ta ? esc(v.mo_ta) : '<span class="cvx-muc__trong">Không có mô tả.</span>'}</p>
        ${ketQua ? `<p class="cvx-ketqua"><b>Kết quả:</b> ${esc(ketQua)}</p>` : ""}
      </section>
      <section class="cvx-muc"><h3 class="cvx-muc__tieu">Liên kết</h3>${cvxVeLienKet(v)}</section>
      <section class="cvx-muc"><h3 class="cvx-muc__tieu">Lịch sử hoạt động</h3>${cvxVeLichSu(d)}</section>
    </div>`;
}

/* ---------------- thao tác ---------------- */

async function cvxPut(id, than, xong) {
  try {
    await api(`/cong-viec/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(than) });
    if (xong) toast(xong);
    await cvxLamMoi(true);
    return true;
  } catch (e) { toast(e.message, true); return false; }
}

async function cvxLam(ma) {
  const d = cvx.chiTiet;
  if (!d) return;
  const v = d.cong_viec;
  const id = v.id;
  if (ma === "nhan") return cvxPut(id, { nguoi_nhan: state.toiId, trang_thai: "dang_lam" }, "Bạn đã nhận việc này.");
  if (ma === "bat-dau") return cvxPut(id, { trang_thai: "dang_lam" }, "Đã chuyển sang Đang thực hiện.");
  if (ma === "mo-lai") return cvxPut(id, { trang_thai: "dang_lam" }, "Đã mở lại việc.");
  if (ma === "don") { await cvMoKetQua(id, true); return; }
  if (ma === "xong-nhanh") {
    const o = $("[data-cvx-xong-form] textarea", cvx.el);
    if (o) { o.focus(); o.scrollIntoView({ behavior: "smooth", block: "center" }); }
    return;
  }
  if (ma === "huy") {
    const r = await hoiHop({
      tieu_de: "Hủy việc này?", phu: v.tieu_de, nut: "Hủy việc", nguy_hiem: true,
      truong: [{
        name: "ghi_chu", label: "Lý do", maxlength: 500, required: true,
        placeholder: "Khách đã tự xử lý"
      }]
    });
    if (!r) return;
    return cvxPut(id, { trang_thai: "huy", ghi_chu: r.ghi_chu }, "Đã hủy việc — người liên quan được báo.");
  }
  if (ma === "giao") {
    let ds;
    try { ds = await cvxNguoiNhan(id); } catch (e) { toast(e.message, true); return; }
    cvxCt.chon = { ds, gia_tri: v.nguoi_nhan || "", ghi_chu: "" };
    cvxVeChiTiet();
    $(".cvx-muc--chon", cvx.el)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    $(".cvx-muc--chon input[type=radio]:checked, .cvx-muc--chon input[type=radio]", cvx.el)?.focus();
    return;
  }
  if (ma === "sua") {
    const r = await hoiHop({
      tieu_de: "Sửa việc", nut: "Lưu", truong: [
        { name: "tieu_de", label: "Việc cần làm", required: true, maxlength: 200, value: v.tieu_de },
        { name: "mo_ta", label: "Mô tả", type: "textarea", rows: 3, maxlength: 5000, value: v.mo_ta || "" },
        {
          name: "uu_tien", label: "Mức ưu tiên", type: "select", value: v.uu_tien_hien_thi || "thuong",
          options: (d.uu_tien_don_gian || [{ ma: "thuong", nhan: "Bình thường" }, { ma: "gap", nhan: "Khẩn cấp" }])
            .map((u) => ({ value: u.ma, label: u.nhan }))
        },
        {
          name: "han", label: "Hạn", type: "date", hint: "để trống là bỏ hạn",
          value: v.han ? String(v.han).slice(0, 10) : ""
        },
      ]
    });
    if (!r) return;
    const than = { tieu_de: r.tieu_de, mo_ta: r.mo_ta, uu_tien: r.uu_tien };
    if (r.han) than.han = cvxHan(r.han); else than.xoa_han = true;
    return cvxPut(id, than, "Đã lưu việc.");
  }
}

async function cvxLuuChon() {
  const d = cvx.chiTiet;
  const c = cvxCt.chon;
  if (!d || !c) return;
  const v = d.cong_viec;
  const chon = $(".cvx-muc--chon input[type=radio]:checked", cvx.el);
  const giaTri = chon ? chon.value : "";
  if (!chon || (giaTri === "" && !v.nguoi_nhan)) { toast("Chọn một người nhận.", true); return; }
  if (String(giaTri) === String(v.nguoi_nhan || "")) { toast("Việc đang ở đúng người này rồi.", true); return; }
  const than = giaTri ? { nguoi_nhan: giaTri } : { xoa_nguoi_nhan: true };
  const ghiChu = ($(".cvx-muc--chon [name=cvx_ghi_chu]", cvx.el)?.value || "").trim();
  if (ghiChu) than.ghi_chu = ghiChu;
  cvxCt.chon = null;
  const ok = await cvxPut(v.id, than, giaTri ? "Đã giao — người nhận được báo." : "Đã thu hồi người nhận.");
  if (!ok) { cvxCt.chon = c; cvxVeChiTiet(); }
}

async function cvxXongNhanh(form) {
  const d = cvx.chiTiet;
  if (!d) return;
  const o = form.querySelector("textarea[name=ket_qua]");
  const loi = form.querySelector(".cvx-xong__loi");
  const kq = (o.value || "").trim();
  if (!kq) {
    loi.textContent = "Ghi một câu kết quả trước khi hoàn thành — người sau cần biết đã làm gì.";
    o.focus();
    return;
  }
  const nut = form.querySelector("button[type=submit]");
  nut.disabled = true;
  const ok = await cvxPut(d.cong_viec.id, { trang_thai: "xong", ket_qua: kq }, "Đã hoàn thành.");
  if (ok) cvxCt.ketQua = "";
  else nut.disabled = false;
}

/* Sự kiện của ngăn — gắn MỘT lần lên khung tab (ngăn vẽ lại liên tục). */
function cvxBatSuKienNgan(el) {
  el.addEventListener("click", async (e) => {
    if (!e.target.closest("#cvxCt")) return;
    if (e.target.closest("[data-cvx-dong]")) { cvxDongNgan(); return; }
    const ls = e.target.closest("[data-cvx-ls]");
    if (ls) { cvxCt.locLs = ls.dataset.cvxLs; cvxVeChiTiet(); return; }
    const mau = e.target.closest("[data-cvx-mau]");
    if (mau) {
      const o = $("[data-cvx-xong-form] textarea", el);
      if (o) { o.value = mau.dataset.cvxMau; cvxCt.ketQua = o.value; o.focus(); }
      return;
    }
    if (e.target.closest("[data-cvx-chon-thoi]")) { cvxCt.chon = null; cvxVeChiTiet(); return; }
    if (e.target.closest("[data-cvx-chon-luu]")) { await cvxLuuChon(); return; }
    const lam = e.target.closest("[data-cvx-lam]");
    if (lam) {
      const menu = lam.closest("details");
      if (menu) menu.open = false;
      await cvxLam(lam.dataset.cvxLam);
    }
  });
  el.addEventListener("submit", (e) => {
    const f = e.target.closest("[data-cvx-xong-form]");
    if (!f) return;
    e.preventDefault();
    cvxXongNhanh(f);
  });
  el.addEventListener("input", (e) => {
    if (e.target.matches("[data-cvx-xong-form] textarea")) cvxCt.ketQua = e.target.value;
    if (e.target.matches("[name=cvx_ghi_chu]") && cvxCt.chon) cvxCt.chon.ghi_chu = e.target.value;
  });
  el.addEventListener("change", (e) => {
    if (e.target.matches("[name=cvx_nguoi]") && cvxCt.chon) {
      cvxCt.chon.gia_tri = e.target.value;
      $$(".cvx-muc--chon .cvx-ng", el).forEach((l) => l.classList.toggle("is-on", l.contains(e.target)));
    }
  });
}

/* Esc đóng ngăn — trừ khi hộp hỏi chung hay chuông đang mở: Esc là của chúng. */
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !cvx.chiTiet || hoiDangMo) return;
  if (typeof chuong !== "undefined" && chuong.mo) return;
  if (document.querySelector(".cvx-tao:not([hidden])")) return;
  if (!tabDangHien("cv-danh-sach")) return;
  cvxDongNgan();
});
/* Khổ màn đổi (xoay máy, kéo cửa sổ): ngăn đang mở phải đổi theo kiểu
   tấm phủ ↔ cột phải, kể cả khoá cuộn. */
window.matchMedia("(max-width: 1180px)").addEventListener?.("change", () => {
  if (cvx.chiTiet) document.body.classList.toggle("cvx-khoa-cuon", cvxNganHep());
});
/* ================= CÔNG VIỆC — ngăn "Việc mới" (UX-14-03, UX-14-04) =================
 *
 * Tạo việc trong một NGĂN KÉO bên phải (điện thoại: toàn màn), không trong
 * hộp hỏi chung `hoiHop`. Hộp ấy là lớp phủ của màn đăng nhập: một cột hẹp
 * giữa hai vùng trắng lớn, không chỗ cho thẻ liên kết hay danh sách gợi ý —
 * đo được 1366px: ô nhập rộng 320px, hai bên trống hơn 500px mỗi bên.
 *
 * Ngăn nằm ở <body>, không trong màn Công việc: nút "+ Tạo việc" của hội
 * thoại mở nó ngay trên hội thoại, người trực không phải rời khách đang chat.
 *
 * Ba thứ trước đây phải gõ tay hoặc không thấy:
 *   · liên kết (hội thoại, khách, đơn) hiện thành THẺ, không phải câu phụ;
 *   · mã đơn có GỢI Ý theo khách (`/cong-viec/goi-y-don`, quyền `don.doc`,
 *     phạm vi kênh) — gõ tay vẫn được, máy chủ kiểm cùng luật phạm vi;
 *   · tạo từ hội thoại thì mô tả điền sẵn vài tin khách gần nhất NGUYÊN
 *     VĂN (`/cong-viec/ngu-canh-tao`, không gọi mô hình), sửa được trước khi lưu.
 */

const cvxTao = {
  nhom: "cskh", nguCanh: {}, khach: null, hoiThoai: null, don: null,
  goiY: [], goiYCskh: [], chonGoiY: -1,
  ganDay: null, viecMo: [], deXuatCho: [], quayVe: null, hen: null, dangGui: false, moTaGoiY: "",
};

function cvxTaoKhung() {
  let o = $("#cvxTao");
  if (o) return o;
  o = document.createElement("div");
  o.id = "cvxTao";
  o.className = "cvx-tao";
  o.hidden = true;
  o.innerHTML = `<div class="cvx-tao__nen" data-cvx-tao-dong></div>
    <section class="cvx-tao__ngan" role="dialog" aria-modal="true" aria-labelledby="cvxTaoTen">
      <form class="cvx-tao__form" id="cvxTaoForm" novalidate></form>
    </section>`;
  document.body.append(o);
  cvxTaoBatSuKien(o);
  return o;
}

function cvxTaoDong() {
  const o = $("#cvxTao");
  if (!o || o.hidden) return;
  o.hidden = true;
  document.body.classList.remove("cvx-khoa-cuon");
  clearTimeout(cvxTao.hen);
  const ve = cvxTao.quayVe;
  cvxTao.quayVe = null;
  if (ve && document.contains(ve)) ve.focus({ preventScroll: true });
}

/* ---------------- vẽ ---------------- */

function cvxTaoVeLienKet() {
  const the = [];
  const khoaHt = Boolean(cvxTao.nguCanh.conversation_id);
  const khoaDon = Boolean(cvxTao.nguCanh.order_id);
  if (cvxTao.hoiThoai) {
    the.push(`<span class="cvx-the"><span class="cvx-the__loai">Hội thoại</span>${
      esc(cvxTao.hoiThoai.kenh || "đang mở")}${
      khoaHt ? "" : '<button type="button" class="cvx-the__bo" data-cvx-tao-bo-cskh aria-label="Bỏ gắn hội thoại">✕</button>'
    }</span>`);
  }
  if (cvxTao.khach) {
    the.push(`<span class="cvx-the"><span class="cvx-the__loai">Khách</span>${esc(cvxTao.khach.ten)}${
      (khoaHt || khoaDon) ? "" : (cvxTao.hoiThoai ? "" : '<button type="button" class="cvx-the__bo" data-cvx-tao-bo-cskh aria-label="Bỏ gắn khách">✕</button>')
    }</span>`);
  }
  if (cvxTao.don) {
    const nhan = (typeof ORDER_LABEL !== "undefined" && ORDER_LABEL[cvxTao.don.trang_thai]) || "";
    the.push(`<span class="cvx-the cvx-the--don"><span class="cvx-the__loai">Đơn</span>${esc(cvxTao.don.ma_don)}${
      nhan ? ` · ${esc(nhan)}` : ""}${
      khoaDon ? "" : `<button type="button" class="cvx-the__bo" data-cvx-tao-bo-don aria-label="Bỏ gắn đơn ${esc(cvxTao.don.ma_don)}">✕</button>`
    }</span>`);
  }
  const o = $("#cvxTaoLienKet");
  if (!o) return;
  if (the.length) {
    o.innerHTML = the.join("");
  } else {
    o.innerHTML = cvxTao.nhom === "don_hang"
      ? '<span class="cvx-muc__trong">Bắt buộc chọn hoặc nhập mã đơn hàng cho công việc Đơn hàng.</span>'
      : '<span class="cvx-muc__trong">Bắt buộc chọn hội thoại hoặc khách hàng cho công việc CSKH.</span>';
  }
}

function cvxTaoVeGanDay() {
  const o = $("#cvxTaoGanDay");
  if (!o) return;
  const ds = cvxTao.ganDay;
  if (cvxTao.nhom !== "don_hang" || ds === null || !cvxTao.khach) { o.innerHTML = ""; return; }
  o.innerHTML = ds.length
    ? `<span class="cvx-tao__nho">Đơn gần đây của khách:</span>${ds.map((d, i) =>
        `<button type="button" class="chip" data-cvx-tao-gan-day="${i}">${esc(d.ma_don)}${
          ORDER_LABEL && ORDER_LABEL[d.trang_thai] ? ` · ${esc(ORDER_LABEL[d.trang_thai])}` : ""}</button>`).join("")}`
    : '<span class="cvx-tao__nho">Khách này chưa có đơn nào.</span>';
}

function cvxTaoVeGoiY() {
  const ds = $("#cvxTaoGoiY");
  const o = $("#cvxTaoDon");
  if (!ds || !o) return;
  const mo = cvxTao.goiY.length > 0 && document.activeElement === o;
  ds.hidden = !mo;
  o.setAttribute("aria-expanded", String(mo));
  ds.innerHTML = cvxTao.goiY.map((d, i) => `<li role="option" id="cvxGoiY${i}" class="cvx-goi-y${
      i === cvxTao.chonGoiY ? " is-on" : ""}" data-cvx-tao-goi-y="${i}" aria-selected="${i === cvxTao.chonGoiY}">
      <b>${esc(d.ma_don)}</b><span>${esc((ORDER_LABEL && ORDER_LABEL[d.trang_thai]) || d.trang_thai)} · ${
        num(d.tong_tien)}đ · ${esc(d.khach_ten || "")} · ${esc(clock(d.tao_luc))}</span></li>`).join("");
  if (cvxTao.chonGoiY >= 0) o.setAttribute("aria-activedescendant", `cvxGoiY${cvxTao.chonGoiY}`);
  else o.removeAttribute("aria-activedescendant");
}

function cvxTaoVeGoiYCskh() {
  const ds = $("#cvxTaoGoiYCskh");
  const o = $("#cvxTaoCskh");
  if (!ds || !o) return;
  const mo = cvxTao.goiYCskh.length > 0 && document.activeElement === o;
  ds.hidden = !mo;
  o.setAttribute("aria-expanded", String(mo));
  ds.innerHTML = cvxTao.goiYCskh.map((m, i) => `<li role="option" id="cvxCskh${i}" class="cvx-goi-y${
      i === cvxTao.chonGoiY ? " is-on" : ""}" data-cvx-tao-chon-cskh="${i}" aria-selected="${i === cvxTao.chonGoiY}">
      <b>${esc(m.khach_ten || m.ten)}</b><span>${m.loai === "ht"
        ? `Hội thoại · ${esc(m.kenh || "")}`
        : `Khách hàng${m.sdt_duoi ? ` · ***${esc(m.sdt_duoi)}` : ""}`}</span></li>`).join("");
}

function cvxTaoVeViecMo() {
  const o = $("#cvxTaoViecMo");
  if (!o) return;
  const ds = cvxTao.viecMo || [];
  const dx = cvxTao.deXuatCho || [];
  o.hidden = !ds.length && !dx.length;
  const phan = [];
  if (ds.length) {
    phan.push(`<b>Đang có ${ds.length} việc chưa xong</b> — kiểm tra trước khi tạo trùng: ${ds.map((v) =>
      `<button type="button" class="btn btn--sm btn--ghost" data-cvx-tao-mo-viec="${esc(v.id)}">${
        esc(v.tieu_de)} · ${esc(v.nhan_trang_thai)}</button>`).join("")}`);
  }
  if (dx.length) {
    phan.push(`<b>Đang có ${dx.length} đề xuất AI chờ duyệt</b> (${dx.map((x) => esc(x.tieu_de)).join(", ")}) — hãy duyệt/từ chối đề xuất AI trước khi tạo việc trùng.`);
  }
  o.innerHTML = phan.join("<br>");
}

function cvxTaoDongBoNhom() {
  const laDon = cvxTao.nhom === "don_hang";
  const hopDon = $("#cvxTaoHopDon");
  const hopCskh = $("#cvxTaoHopCskh");
  if (hopDon) hopDon.hidden = !laDon;
  if (hopCskh) hopCskh.hidden = laDon;
  cvxTaoVeLienKet();
  cvxTaoVeGanDay();
}

function cvxTaoVe(nguoi) {
  const giao = cvxCo("cong_viec.giao");
  const xemDon = cvxCo("don.doc");
  const xemHt = cvxCo("hoi_thoai.doc");
  const ten = cvxTao.nguCanh.ten_khach || cvxTao.nguCanh.ma_don;
  const dau = [["", "Chưa phân công", "người điều phối được báo"], ["__toi", "Tôi làm", ""]];
  $("#cvxTaoForm").innerHTML = `
    <div class="cvx-tao__dau">
      <h2 class="cvx-tao__ten" id="cvxTaoTen">Việc mới${ten ? ` — ${esc(ten)}` : ""}</h2>
      <button type="button" class="btn btn--sm btn--ghost" data-cvx-tao-dong aria-label="Đóng">✕</button>
    </div>
    <div class="cvx-tao__than">
      <fieldset class="cvx-tao__ut"><legend>Loại công việc</legend>
        <label class="cvx-ut-chon"><input type="radio" name="nhom_viec" value="cskh"${cvxTao.nhom === "cskh" ? " checked" : ""}><span>CSKH</span></label>
        <label class="cvx-ut-chon"><input type="radio" name="nhom_viec" value="don_hang"${cvxTao.nhom === "don_hang" ? " checked" : ""}><span>Đơn hàng</span></label>
      </fieldset>
      <div class="cvx-tao__lk" id="cvxTaoLienKet" aria-label="Đối tượng liên kết"></div>
      <div class="field cvx-tao__don" id="cvxTaoHopCskh"${cvxTao.nhom === "cskh" ? "" : " hidden"}>
        <span id="cvxTaoCskhNhan">Hội thoại / Khách hàng <em class="hint">${xemHt ? "tìm tên khách hoặc SĐT" : "chọn từ màn Hội thoại"}</em></span>
        <div class="cvx-tao__hop">
          <input id="cvxTaoCskh" maxlength="80" autocomplete="off" placeholder="Tìm khách hàng hoặc hội thoại…" aria-labelledby="cvxTaoCskhNhan"
            role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="cvxTaoGoiYCskh">
          <ul class="cvx-goi-y-ds" id="cvxTaoGoiYCskh" role="listbox" hidden></ul>
        </div>
      </div>
      <div class="field cvx-tao__don" id="cvxTaoHopDon"${cvxTao.nhom === "don_hang" ? "" : " hidden"}>
        <span id="cvxTaoDonNhan">Đơn hàng liên quan <em class="hint">${
          xemDon ? (cvxTao.khach ? "gợi ý theo khách hoặc gõ mã đơn" : "gõ mã đơn (ĐH-…)") : "gõ đúng mã đơn"
        }</em></span>
        <div class="cvx-tao__hop">
          <input id="cvxTaoDon" maxlength="60" autocomplete="off" placeholder="ĐH-…" aria-labelledby="cvxTaoDonNhan"
            ${xemDon ? 'role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="cvxTaoGoiY"' : ""}>
          <ul class="cvx-goi-y-ds" id="cvxTaoGoiY" role="listbox" hidden></ul>
        </div>
        <div class="cvx-tao__gan-day" id="cvxTaoGanDay"></div>
      </div>
      <div class="cvx-tao__canh" id="cvxTaoViecMo" role="status" hidden></div>
      <label class="field"><span>Tiêu đề</span>
        <input name="tieu_de" required maxlength="200" minlength="3" autocomplete="off"
          placeholder="Gọi lại chị Hoa xác nhận địa chỉ giao hàng"></label>
      <label class="field"><span>Mô tả <em class="hint" id="cvxTaoMoTaGoiY"></em></span>
        <textarea name="mo_ta" rows="4" maxlength="5000"
          placeholder="${cvxTao.nguCanh.conversation_id ? "Đang lấy tin khách gần nhất…" : "Chi tiết cần lưu ý để xử lý"}"></textarea></label>
      <div class="cvx-tao__hai">
        <fieldset class="cvx-tao__ut"><legend>Mức ưu tiên</legend>
          <label class="cvx-ut-chon"><input type="radio" name="uu_tien" value="thuong" checked><span>Bình thường</span></label>
          <label class="cvx-ut-chon"><input type="radio" name="uu_tien" value="gap"><span>Khẩn cấp</span></label>
        </fieldset>
        <label class="field"><span>Hạn xử lý <em class="hint">không bắt buộc</em></span>
          <input type="date" name="han"></label>
      </div>
      <fieldset class="cvx-tao__pc"><legend>Người phụ trách</legend>
        ${cvxVeDsNguoi("phan_cong", giao ? nguoi : [], giao ? "" : "__toi", dau)}
      </fieldset>
    </div>
    <div class="cvx-tao__chan">
      <p class="cvx-tao__loi" id="cvxTaoLoi" role="alert"></p>
      <button type="button" class="btn btn--ghost" data-cvx-tao-dong>Hủy</button>
      <button type="submit" class="btn btn--primary" id="cvxTaoGui">Tạo việc</button>
    </div>`;
  cvxTaoDongBoNhom();
  cvxTaoVeViecMo();
}

/* ---------------- dữ liệu ---------------- */

async function cvxTaoNapNguCanh() {
  const cid = cvxTao.nguCanh.conversation_id;
  const oid = cvxTao.nguCanh.order_id;
  if (!cid && !oid) return;
  const q = cid ? `conversation_id=${encodeURIComponent(cid)}` : `order_id=${encodeURIComponent(oid)}`;
  const o = $("#cvxTaoForm [name=mo_ta]");
  try {
    const d = await api(`/cong-viec/ngu-canh-tao?${q}`);
    if ($("#cvxTao").hidden) return;
    if (d.hoi_thoai) cvxTao.hoiThoai = d.hoi_thoai;
    if (d.khach) cvxTao.khach = d.khach;
    if (d.don) cvxTao.don = d.don;
    cvxTao.viecMo = d.viec_mo || [];
    cvxTao.deXuatCho = d.de_xuat_cho || [];
    cvxTao.ganDay = d.don_gan_day ?? null;
    cvxTao.moTaGoiY = d.mo_ta_goi_y || "";
    if (o && !o.value.trim() && cvxTao.moTaGoiY) {
      o.value = cvxTao.moTaGoiY;
      $("#cvxTaoMoTaGoiY").innerHTML = `trích nguyên văn tin khách — sửa lại cho gọn
        <button type="button" class="cvx-tao__bo-trich" data-cvx-tao-bo-trich>Bỏ trích dẫn</button>`;
    }
    if (o) o.placeholder = "Chi tiết cần lưu ý để xử lý";
    cvxTaoDongBoNhom();
    cvxTaoVeViecMo();
  } catch (e) {
    if (o) o.placeholder = "Gõ mô tả chi tiết cho công việc.";
    console.warn("Không tải được ngữ cảnh tạo việc", e);
  }
}

async function cvxTaoTimDon(q) {
  if (!cvxCo("don.doc")) return;
  const tham = new URLSearchParams({ q, limit: "8" });
  if (cvxTao.khach) tham.set("contact_id", cvxTao.khach.id);
  try {
    const d = await api(`/cong-viec/goi-y-don?${tham}`);
    cvxTao.goiY = d.don || [];
  } catch (e) { cvxTao.goiY = []; console.warn("Không tải được gợi ý đơn", e); }
  cvxTao.chonGoiY = cvxTao.goiY.length ? 0 : -1;
  cvxTaoVeGoiY();
}

async function cvxTaoTimCskh(q) {
  if (!cvxCo("hoi_thoai.doc")) return;
  try {
    const d = await api(`/cong-viec/goi-y-cskh?q=${encodeURIComponent(q)}&limit=8`);
    const ds = (d.hoi_thoai || []).map((h) => ({
      loai: "ht", id: h.id, contact_id: h.contact_id, khach_ten: h.khach_ten, kenh: h.kenh,
    }));
    const daCoKhach = new Set(ds.map((x) => x.contact_id).filter(Boolean));
    for (const k of (d.khach || [])) {
      if (!daCoKhach.has(k.id)) ds.push({ loai: "kh", id: k.id, ten: k.ten, sdt_duoi: k.sdt_duoi });
    }
    cvxTao.goiYCskh = ds;
  } catch (e) { cvxTao.goiYCskh = []; console.warn("Không tải được gợi ý CSKH", e); }
  cvxTao.chonGoiY = cvxTao.goiYCskh.length ? 0 : -1;
  cvxTaoVeGoiYCskh();
}

function cvxTaoChonDon(d) {
  if (!d) return;
  cvxTao.don = { id: d.id, ma_don: d.ma_don, trang_thai: d.trang_thai };
  cvxTao.goiY = [];
  const o = $("#cvxTaoDon");
  if (o) o.value = "";
  cvxTaoVeGoiY();
  cvxTaoVeLienKet();
}

function cvxTaoChonCskh(m) {
  if (!m) return;
  if (m.loai === "ht") {
    cvxTao.hoiThoai = { id: m.id, kenh: m.kenh };
    cvxTao.khach = m.contact_id ? { id: m.contact_id, ten: m.khach_ten } : { id: null, ten: m.khach_ten };
    if (!cvxTao.khach.id) cvxTao.khach = null;
  } else {
    cvxTao.hoiThoai = null;
    cvxTao.khach = { id: m.id, ten: m.ten };
  }
  cvxTao.goiYCskh = [];
  const o = $("#cvxTaoCskh");
  if (o) o.value = "";
  cvxTaoVeGoiYCskh();
  cvxTaoVeLienKet();
}

/* ---------------- mở / gửi ---------------- */

async function cvxTaoViec(ngu_canh = {}) {
  const o = cvxTaoKhung();
  cvxTao.nguCanh = ngu_canh || {};
  cvxTao.nhom = ngu_canh.nhom_viec || (ngu_canh.order_id ? "don_hang" : "cskh");
  cvxTao.khach = ngu_canh.contact_id ? { id: ngu_canh.contact_id, ten: ngu_canh.ten_khach || "Khách" } : null;
  cvxTao.hoiThoai = ngu_canh.conversation_id ? { id: ngu_canh.conversation_id, kenh: "" } : null;
  cvxTao.don = ngu_canh.order_id ? { id: ngu_canh.order_id, ma_don: ngu_canh.ma_don || "", trang_thai: ngu_canh.order_trang_thai || "" } : null;
  cvxTao.goiY = []; cvxTao.goiYCskh = []; cvxTao.chonGoiY = -1;
  cvxTao.ganDay = null; cvxTao.viecMo = []; cvxTao.deXuatCho = []; cvxTao.moTaGoiY = ""; cvxTao.dangGui = false;
  cvxTao.quayVe = document.activeElement;
  let nguoi = [];
  if (cvxCo("cong_viec.giao")) {
    try { nguoi = await cvxNguoiNhan(null); }
    catch (e) { console.warn("Không tải được danh sách người nhận", e); }
  }
  cvxTaoVe(nguoi);
  o.hidden = false;
  document.body.classList.add("cvx-khoa-cuon");
  setTimeout(() => $("#cvxTaoForm [name=tieu_de]")?.focus(), 0);
  cvxTaoNapNguCanh();
}

async function cvxTaoGui() {
  if (cvxTao.dangGui) return;
  const f = $("#cvxTaoForm");
  const loi = $("#cvxTaoLoi");
  const r = Object.fromEntries(new FormData(f).entries());
  for (const k of Object.keys(r)) if (typeof r[k] === "string") r[k] = r[k].trim();
  const nhom = r.nhom_viec || cvxTao.nhom || "cskh";
  const maGo = ($("#cvxTaoDon")?.value || "").trim();

  if (nhom === "cskh" && !cvxTao.hoiThoai && !cvxTao.khach) {
    loi.textContent = "Công việc CSKH bắt buộc gắn hội thoại hoặc khách hàng.";
    $("#cvxTaoCskh")?.focus();
    return;
  }
  if (nhom === "don_hang" && !cvxTao.don && !maGo) {
    loi.textContent = "Công việc Đơn hàng bắt buộc gắn mã đơn hàng hợp lệ.";
    $("#cvxTaoDon")?.focus();
    return;
  }
  if (!r.tieu_de || r.tieu_de.length < 3) {
    loi.textContent = "Ghi tiêu đề công việc (ít nhất 3 ký tự).";
    f.querySelector("[name=tieu_de]").focus();
    return;
  }
  const than = {
    nhom_viec: nhom,
    tieu_de: r.tieu_de,
    mo_ta: r.mo_ta || "",
    uu_tien: r.uu_tien || "thuong",
    han: cvxHan(r.han),
  };
  if (nhom === "don_hang") {
    if (cvxTao.don) than.order_id = cvxTao.don.id;
    else if (maGo) than.ma_don = maGo;
    if (cvxTao.hoiThoai?.id && cvxTao.nguCanh.conversation_id) than.conversation_id = cvxTao.hoiThoai.id;
    if (cvxTao.khach?.id && cvxTao.nguCanh.contact_id) than.contact_id = cvxTao.khach.id;
  } else {
    if (cvxTao.hoiThoai?.id) than.conversation_id = cvxTao.hoiThoai.id;
    if (cvxTao.khach?.id) than.contact_id = cvxTao.khach.id;
  }
  if (r.phan_cong === "__toi") than.nguoi_nhan = state.toiId;
  else if (r.phan_cong) than.nguoi_nhan = r.phan_cong;

  const nut = $("#cvxTaoGui");
  cvxTao.dangGui = true;
  nut.disabled = true;
  nut.textContent = "Đang tạo…";
  loi.textContent = "";
  try {
    const kq = await api("/cong-viec", { method: "POST", body: JSON.stringify(than) });
    toast("Đã tạo việc.");
    cvxTaoDong();
    if (cvx.el && tabDangHien("cv-danh-sach")) { await cvxLamMoi(); await cvxTaiChiTiet(kq.id); }
    if (typeof dhTaiChiTiet === "function" && dhState?.openId && than.order_id && String(dhState.openId) === String(than.order_id)) {
      await dhTaiChiTiet(dhState.openId, false);
    }
    return kq.id;
  } catch (e) {
    loi.textContent = e.message;
  } finally {
    cvxTao.dangGui = false;
    nut.disabled = false;
    nut.textContent = "Tạo việc";
  }
}

/* ---------------- sự kiện ---------------- */

function cvxTaoBatSuKien(o) {
  o.addEventListener("submit", (e) => { e.preventDefault(); cvxTaoGui(); });
  o.addEventListener("click", (e) => {
    if (e.target.closest("[data-cvx-tao-dong]")) { cvxTaoDong(); return; }
    if (e.target.closest("[data-cvx-tao-bo-don]")) {
      cvxTao.don = null; cvxTaoVeLienKet(); $("#cvxTaoDon")?.focus(); return;
    }
    if (e.target.closest("[data-cvx-tao-bo-cskh]")) {
      cvxTao.hoiThoai = null; cvxTao.khach = null; cvxTaoVeLienKet(); $("#cvxTaoCskh")?.focus(); return;
    }
    if (e.target.closest("[data-cvx-tao-bo-trich]")) {
      const m = $("#cvxTaoForm [name=mo_ta]");
      if (m && m.value === cvxTao.moTaGoiY) m.value = "";
      $("#cvxTaoMoTaGoiY").textContent = "";
      m?.focus();
      return;
    }
    const gy = e.target.closest("[data-cvx-tao-goi-y]");
    if (gy) { cvxTaoChonDon(cvxTao.goiY[Number(gy.dataset.cvxTaoGoiY)]); return; }
    const cs = e.target.closest("[data-cvx-tao-chon-cskh]");
    if (cs) { cvxTaoChonCskh(cvxTao.goiYCskh[Number(cs.dataset.cvxTaoChonCskh)]); return; }
    const gd = e.target.closest("[data-cvx-tao-gan-day]");
    if (gd) { cvxTaoChonDon((cvxTao.ganDay || [])[Number(gd.dataset.cvxTaoGanDay)]); return; }
    const mv = e.target.closest("[data-cvx-tao-mo-viec]");
    if (mv) { cvxTaoDong(); window.moCongViec(mv.dataset.cvxTaoMoViec); }
  });
  o.addEventListener("change", (e) => {
    if (e.target.matches("[name=nhom_viec]")) {
      cvxTao.nhom = e.target.value;
      $("#cvxTaoLoi").textContent = "";
      cvxTaoDongBoNhom();
    }
    if (e.target.matches("[name=phan_cong]")) {
      $$(".cvx-tao__pc .cvx-ng", o).forEach((l) => l.classList.toggle("is-on", l.contains(e.target)));
    }
  });
  o.addEventListener("input", (e) => {
    if (e.target.id === "cvxTaoDon" && cvxCo("don.doc")) {
      clearTimeout(cvxTao.hen);
      const q = e.target.value.trim();
      if (q.length < 2 && !cvxTao.khach) { cvxTao.goiY = []; cvxTaoVeGoiY(); return; }
      cvxTao.hen = setTimeout(() => cvxTaoTimDon(q), 250);
    } else if (e.target.id === "cvxTaoCskh" && cvxCo("hoi_thoai.doc")) {
      clearTimeout(cvxTao.hen);
      const q = e.target.value.trim();
      cvxTao.hen = setTimeout(() => cvxTaoTimCskh(q), 250);
    }
  });
  o.addEventListener("focusin", (e) => {
    if (e.target.id === "cvxTaoDon" && cvxCo("don.doc") && !cvxTao.goiY.length) {
      cvxTaoTimDon(e.target.value.trim());
    } else if (e.target.id === "cvxTaoCskh" && cvxCo("hoi_thoai.doc") && !cvxTao.goiYCskh.length) {
      cvxTaoTimCskh(e.target.value.trim());
    }
  });
  o.addEventListener("focusout", (e) => {
    if (e.target.id === "cvxTaoDon") {
      setTimeout(() => { if (document.activeElement !== e.target) cvxTaoVeGoiY(); }, 150);
    } else if (e.target.id === "cvxTaoCskh") {
      setTimeout(() => { if (document.activeElement !== e.target) cvxTaoVeGoiYCskh(); }, 150);
    }
  });
  o.addEventListener("keydown", (e) => {
    if (e.target.id === "cvxTaoDon" && cvxTao.goiY.length) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const n = cvxTao.goiY.length;
        cvxTao.chonGoiY = (cvxTao.chonGoiY + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
        cvxTaoVeGoiY();
      } else if (e.key === "Enter" && cvxTao.chonGoiY >= 0) {
        e.preventDefault();
        cvxTaoChonDon(cvxTao.goiY[cvxTao.chonGoiY]);
      } else if (e.key === "Escape") {
        e.preventDefault(); e.stopPropagation(); cvxTao.goiY = []; cvxTaoVeGoiY();
      }
    } else if (e.target.id === "cvxTaoCskh" && cvxTao.goiYCskh.length) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const n = cvxTao.goiYCskh.length;
        cvxTao.chonGoiY = (cvxTao.chonGoiY + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
        cvxTaoVeGoiYCskh();
      } else if (e.key === "Enter" && cvxTao.chonGoiY >= 0) {
        e.preventDefault();
        cvxTaoChonCskh(cvxTao.goiYCskh[cvxTao.chonGoiY]);
      } else if (e.key === "Escape") {
        e.preventDefault(); e.stopPropagation(); cvxTao.goiYCskh = []; cvxTaoVeGoiYCskh();
      }
    }
  });
}

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || hoiDangMo) return;
  const o = $("#cvxTao");
  if (o && !o.hidden) cvxTaoDong();
});
/* ---------------- SLA & Giờ làm việc (Cấu hình chung → tab cc-sla) ----------------
 *
 * Gắn qua `GAN_TAB['cc-sla']`. Màn này từng là MỘT trang dài bốn khối liền
 * nhau (UX-15-01): người quản trị cuộn qua bảng mục tiêu, danh sách hạn, lịch
 * bảy ngày và ô khoá kỹ thuật mà không biết mình đang ở phần nào. Nay chia
 * bốn khu, mỗi khu một câu hỏi:
 *
 *   1. Mục tiêu & Thời hạn — đồng hồ của ba mục tiêu (giờ làm việc / 24/7)
 *      và số phút theo kênh × mức ưu tiên (`/routing/sla-policies`).
 *   2. Giờ làm việc — lịch CHUNG (agent/core/lich_lam_viec.py): một nguồn cho
 *      hạn SLA, câu báo khách ngoài giờ, quy tắc tự động "ngoài giờ".
 *   3. Cảnh báo — ngưỡng chung, việc làm khi trễ, ngưỡng riêng từng mục tiêu;
 *      ô khoá kỹ thuật (`#api-nhom-sla` trong index.html) dời vào phần
 *      "Nâng cao" thu gọn (UX-15-05).
 *   4. Thứ tự áp dụng & Thử tính — luật ưu tiên giữa các cấu hình và máy tính
 *      hạn gọi `/api/sla/xem-truoc-han` (26b-sla-thu-tinh.js, UX-15-03).
 *
 * MỖI NÚT LƯU CHỈ GỬI ĐIỀU KHU CỦA NÓ HIỆN: đồng hồ và ngưỡng riêng cùng đi
 * qua `PUT /sla/muc-tieu`, nhưng nằm ở hai khu. Lưu ở khu Mục tiêu gửi ngưỡng
 * ĐANG LƯU trên máy chủ, không gửi ô ngưỡng ở khu Cảnh báo — một ô người ta
 * gõ dở rồi bỏ đi không được lặng lẽ thành cấu hình.
 *
 * KHÔNG nằm trong vòng làm mới 6 giây: lịch đang sửa dở mà bị dựng lại là
 * mất trắng, rồi người ta bấm Lưu một lịch cũ. Chỉ vẽ lại khi mở tab hoặc
 * sau khi Lưu.
 *
 * SLA KHÔNG hiện thường trực trong khung hội thoại (phiếu việc mục 15.7) —
 * cảnh báo đi qua chuông, số liệu ở màn Phân tích.
 */
window.GAN_TAB = window.GAN_TAB || {};

const SLA_UU_TIEN = { normal: "thường", low: "thấp", high: "cao", urgent: "gấp" };
const SLA_KHU = [
  ["muc-tieu", "Mục tiêu & Thời hạn"],
  ["gio", "Giờ làm việc"],
  ["canh-bao", "Cảnh báo"],
  ["thu-tinh", "Thứ tự áp dụng & Thử tính"],
];
/* Mỗi mục tiêu: một câu nói nó đo gì, một ví dụ nghiệp vụ (UX-15-02). Ví dụ
   nói rõ điều người ta hay hiểu nhầm nhất — tin tự động không tính. */
const SLA_GIAI_THICH = {
  phan_hoi_dau: {
    y: "Từ lúc khách nhắn tới câu trả lời THẬT đầu tiên của AI hoặc nhân viên.",
    vd: "Đặt 15 phút: khách nhắn 9:00 thì phải có AI/người trả lời thật trước 9:15. Tin tự động \"đã nhận\", câu báo chuyển người hay ngoài giờ KHÔNG tính.",
  },
  phan_hoi_sau_chuyen_giao: {
    y: "Từ lúc AI chuyển cho người tới tin đầu tiên của NHÂN VIÊN.",
    vd: "Đặt 30 phút: AI chuyển lúc 10:00 thì nhân viên phải nhắn khách trước 10:30. Mỗi lần chuyển giao là một hạn riêng.",
  },
  giai_quyet: {
    y: "Từ lúc bắt đầu lượt phục vụ tới khi hội thoại được đánh dấu giải quyết.",
    vd: "Đặt 1 ngày: lượt bắt đầu 9:00 thứ Hai phải xong trước 9:00 thứ Ba (nếu chạy 24/7).",
  },
};
const SLA_CHE_DO_GIAI_THICH = {
  gio_lam_viec: "Đồng hồ dừng ngoài giờ mở cửa và ngày nghỉ — khách nhắn 22:00 thì hạn tính từ giờ mở cửa hôm sau.",
  "24_7": "Đồng hồ chạy liên tục, kể cả ban đêm và ngày lễ — hợp với việc AI trực đêm.",
};

function slaLuc(iso) { return iso ? new Date(iso).toLocaleString("vi-VN") : "—"; }

function slaNguon(n) {
  return n === "csdl" ? "lưu trên dashboard" : "đang lấy từ .env";
}

/* 90 → "1 giờ 30 phút", 1440 → "1 ngày". Số phút nhập vào là số thật lưu
   trong CSDL; dòng này chỉ đọc lại cho người khỏi phải chia nhẩm. */
function slaPhut(p) {
  if (p == null || p === "") return "—";
  let con = Math.round(Number(p));
  const ngay = Math.floor(con / 1440); con -= ngay * 1440;
  const gio = Math.floor(con / 60); con -= gio * 60;
  const phan = [];
  if (ngay) phan.push(`${ngay} ngày`);
  if (gio) phan.push(`${gio} giờ`);
  if (con || !phan.length) phan.push(`${con} phút`);
  return phan.join(" ");
}

function slaGoiY(moTa, vd = "", ten = "") {
  const nhan = ten ? `Giải thích ${ten}` : "Giải thích";
  return `<span class="sla-tip-boc">
    <button type="button" class="sla-goi-y" data-sla-tip aria-expanded="false" aria-label="${esc(nhan)}">?</button>
    <span class="sla-tip" role="tooltip">
      <span class="sla-tip__y">${esc(moTa)}</span>
      ${vd ? `<span class="sla-tip__vd"><b>Ví dụ:</b> ${esc(vd)}</span>` : ""}
    </span>
  </span>`;
}

/* ---------------- khu 1: mục tiêu & thời hạn ---------------- */

function slaVeMucTieu(d, sua) {
  const the = d.muc_tieu.map((m) => {
    const g = SLA_GIAI_THICH[m.ma] || { y: "", vd: "" };
    const ghiChu = `${SLA_CHE_DO_GIAI_THICH[m.che_do] || ""} (${slaNguon(m.nguon_che_do)})`;
    return `<div class="sla-mt" data-sla-mt="${esc(m.ma)}">
      <div class="sla-mt__dau"><b>${esc(m.ten)}</b> ${slaGoiY(g.y, g.vd, m.ten)}</div>
      <label class="field sla-mt__chon"><span>Đồng hồ tính</span>
        <select data-sla-che-do title="${esc(ghiChu)}"${sua ? "" : " disabled"}>${Object.entries(d.che_do).map(([k, v]) =>
          `<option value="${esc(k)}"${k === m.che_do ? " selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
    </div>`;
  }).join("");
  return `<section class="panel">
    <h2 class="panel__head">Ba mục tiêu SLA
      <span class="panel__note">mỗi mục tiêu chọn đồng hồ tính riêng</span></h2>
    <div class="sla-luoi">${the}</div>
    ${sua ? `<div class="rowbtns sla-nut"><button type="button" class="btn btn--sm btn--go" data-sla-luu-mt>Lưu đồng hồ</button>
      <span class="sla-kq" data-sla-kq-mt aria-live="polite"></span></div>` : ""}
  </section>`;
}

function slaTenKenh(kenh, id) {
  if (!id) return "mọi kênh";
  const k = kenh.find((x) => String(x.id) === String(id));
  return k ? (k.display_name || k.channel) : "kênh đã xoá";
}

function slaVeChinhSach(cs, kenh, gioRieng, sua) {
  const conTacDung = gioRieng.con_tac_dung;
  /* Chính sách "mọi kênh" lên đầu, rồi theo kênh, trong mỗi nhóm theo mức. */
  const bac = { urgent: 0, high: 1, normal: 2, low: 3 };
  const xep = [...cs].sort((a, b) => (a.account_id ? 1 : 0) - (b.account_id ? 1 : 0)
    || slaTenKenh(kenh, a.account_id).localeCompare(slaTenKenh(kenh, b.account_id))
    || (bac[a.priority] ?? 9) - (bac[b.priority] ?? 9));
  const dong = xep.map((p) => {
    const gr = p.business_hours && p.business_hours.bat_dau != null
      ? `<span class="sla-mo-ta">giờ riêng ${esc(p.business_hours.bat_dau)}h–${esc(p.business_hours.ket_thuc)}h${
          conTacDung ? "" : " — không còn tác dụng vì đã có lịch chung"}</span>` : "";
    return `<tr>
      <td data-nhan="Kênh">${esc(slaTenKenh(kenh, p.account_id))}${gr}</td>
      <td data-nhan="Mức"><span class="tag tag--plain">${esc(SLA_UU_TIEN[p.priority] || p.priority)}</span>${
        p.active ? "" : ' <span class="tag tag--halt">tắt</span>'}</td>
      <td data-nhan="Phản hồi đầu">${esc(slaPhut(p.first_response_minutes))}</td>
      <td data-nhan="Sau chuyển giao">${p.handover_response_minutes ? esc(slaPhut(p.handover_response_minutes)) : '<span class="sla-mo-ta">không đặt</span>'}</td>
      <td data-nhan="Giải quyết">${esc(slaPhut(p.resolution_minutes))}</td>
    </tr>`;
  }).join("");
  const iconRong = `<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>`;
  const bang = cs.length ? `<div class="bang-cuon"><table class="bang sla-bang">
      <thead><tr><th>Kênh</th><th>Mức ưu tiên</th><th>Phản hồi đầu</th><th>Sau chuyển giao</th><th>Giải quyết</th></tr></thead>
      <tbody>${dong}</tbody></table></div>`
    : `<div class="sla-rong">
        <div class="sla-rong__icon">${iconRong}</div>
        <p class="sla-rong__ten">Chưa có chính sách thời hạn SLA</p>
        <p class="sla-mo-ta">Chưa hội thoại nào được đặt hạn. Thêm chính sách chung cho mọi kênh hoặc riêng từng kênh để bắt đầu đo và cảnh báo.</p>
        ${sua ? '<button type="button" class="btn btn--sm btn--primary" data-sla-mo-them-cs>+ Thêm chính sách đầu tiên</button>' : ""}
      </div>`;
  const oKenh = '<option value="">mọi kênh</option>' + kenh.map((k) =>
    `<option value="${esc(k.id)}">${esc(k.display_name || k.channel)}</option>`).join("");
  return `<section class="panel">
    <div class="panel__head sla-head-nut">
      <span>Chính sách thời hạn SLA
        <span class="panel__note">chỉ để đo và cảnh báo — không tự đóng hội thoại</span></span>
      <span class="sla-head-nut__phai">
        <button type="button" class="btn btn--sm btn--ghost" data-sla-khu="thu-tinh">Thử tính hạn →</button>
        ${sua ? '<button type="button" class="btn btn--sm btn--primary" data-sla-mo-them-cs>+ Thêm chính sách</button>' : ""}
      </span>
    </div>
    <p class="sla-chu">Ưu tiên chính sách <b>đúng kênh</b> trước, sau đó <b>mọi kênh</b>; đúng mức ưu tiên trước, sau đó mức <b>thường</b>.</p>
    ${bang}
    ${sua ? `<details class="nang-cao sla-them" data-sla-them-cs>
      <summary>Thêm hoặc cập nhật chính sách thời hạn</summary>
      <form class="form" data-sla-form-cs>
      <div class="form__row sla-cs-hang">
        <label class="field"><span>Kênh</span><select name="account_id">${oKenh}</select></label>
        <label class="field"><span>Mức ưu tiên</span><select name="priority">${Object.entries(SLA_UU_TIEN).map(([k, v]) =>
          `<option value="${k}">${v}</option>`).join("")}</select></label>
        <label class="field"><span>Phản hồi đầu (phút)</span>
          <input name="first_response_minutes" type="number" min="1" max="43200" value="15" required></label>
        <label class="field"><span>Sau chuyển giao (phút) <em class="hint">trống = không đặt</em></span>
          <input name="handover_response_minutes" type="number" min="1" max="43200" placeholder="vd 30"></label>
        <label class="field"><span>Giải quyết (phút) <em class="hint">1440 = 1 ngày</em></span>
          <input name="resolution_minutes" type="number" min="1" max="525600" value="1440" required></label>
      </div>
      <div class="rowbtns"><button type="submit" class="btn btn--sm btn--primary">Lưu thời hạn</button></div>
      <p class="sla-mo-ta">Cùng kênh và mức ưu tiên sẽ cập nhật hạn cũ. Hội thoại đang chạy giữ hạn đã đặt; hạn mới áp cho hội thoại mới sau khi lưu.</p>
    </form></details>` : ""}
  </section>`;
}

/* ---------------- khu 2: giờ làm việc ---------------- */

/* Gom NGÀY LIỀN NHAU cùng giờ: "Thứ Hai – Thứ Sáu: 08:00–21:00" (UX-15-04).
   Đọc từ đúng dữ liệu sẽ gửi đi (slaGomLich) nên bản tóm tắt luôn nói điều
   nút Lưu sẽ lưu, kể cả khi đang sửa dở. */
function slaGomNgay(tuan, ten) {
  const nhom = [];
  tuan.forEach((x, i) => {
    const khoa = x.nghi ? "nghi" : `${x.mo}-${x.dong}`;
    const cuoi = nhom[nhom.length - 1];
    if (cuoi && cuoi.khoa === khoa) cuoi.den = i;
    else nhom.push({ khoa, tu: i, den: i, x });
  });
  return nhom.map((g) => ({
    ngay: g.tu === g.den ? ten[g.tu] : `${ten[g.tu]} – ${ten[g.den]}`,
    gio: g.x.nghi ? "nghỉ" : `${g.x.mo}–${g.x.dong === "24:00" ? "hết ngày" : g.x.dong}`,
    nghi: g.x.nghi,
  }));
}

function slaVeTomTat(tuan, ten, bat) {
  if (!bat) return '<span class="tag tag--plain">Trực 24/7 — không tính giờ mở cửa</span>';
  return slaGomNgay(tuan, ten).map((g) =>
    `<span class="sla-ngay${g.nghi ? " sla-ngay--nghi" : ""}"><b>${esc(g.ngay)}</b> ${esc(g.gio)}</span>`).join("");
}

function slaChuNgay(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  const t = new Date(Date.UTC(y, m - 1, d));
  const thu = ["Chủ nhật", "Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy"][t.getUTCDay()];
  return `${thu}, ${String(d).padStart(2, "0")}/${String(m).padStart(2, "0")}/${y}`;
}

function slaVeNgayLe(x, sua, homNay, chuaLuu = false) {
  const qua = x.ngay < homNay;
  return `<li class="sla-le${qua ? " sla-le--qua" : ""}" data-sla-le="${esc(x.ngay)}" data-sla-le-ten="${esc(x.ten || "")}">
    <span class="sla-le__ngay">${esc(slaChuNgay(x.ngay))}</span>
    <span class="sla-le__ten">${esc(x.ten || "Ngày nghỉ")}${qua ? ' <span class="tag tag--plain">đã qua</span>' : ""}${
      chuaLuu ? ' <span class="tag tag--assist">chưa lưu</span>' : ""}</span>
    ${sua ? `<button type="button" class="btn btn--sm btn--ghost" data-sla-bo-le="${esc(x.ngay)}" aria-label="Bỏ ngày ${esc(x.ngay)}">✕</button>` : ""}
  </li>`;
}

function slaHomNay() {
  return new Date(Date.now() + 7 * 3600e3).toISOString().slice(0, 10);
}

function slaVeLich(d, sua) {
  const l = d.lich;
  const ten = l.tuan.map((x) => x.thu);
  const ngay = l.tuan.map((x, i) => `<tr data-sla-thu="${i}">
      <td class="sla-tuan__thu">${esc(x.thu)}</td>
      <td><label class="sla-o-mo"><input type="checkbox" aria-label="${esc(x.thu)} mở cửa" data-sla-mo-cua${x.nghi ? "" : " checked"}${
        sua ? "" : " disabled"}><span class="sla-o-mo__chu">${x.nghi ? "Nghỉ" : "Mở"}</span></label></td>
      <td><input type="time" aria-label="${esc(x.thu)} mở cửa" data-sla-gio-mo value="${esc(x.mo || "08:00")}"${sua ? "" : " disabled"}></td>
      <td><input type="time" aria-label="${esc(x.thu)} đóng cửa" data-sla-gio-dong value="${esc(x.dong === "24:00" ? "23:59" : (x.dong || "21:00"))}"${
        sua ? "" : " disabled"}></td>
    </tr>`).join("");
  const homNay = slaHomNay();
  const le = [...l.ngay_nghi].sort((a, b) => a.ngay.localeCompare(b.ngay))
    .map((x) => slaVeNgayLe(x, sua, homNay)).join("");
  const tt = d.trang_thai;
  const nguon = l.nguon === "csdl"
    ? `Lịch lưu trên dashboard — sửa bởi ${esc(l.sua_boi || "?")} lúc ${esc(slaLuc(l.sua_luc))}.`
    : "Đang dùng cấu hình .env (cùng một khung giờ cho mọi ngày, chưa có ngày lễ).";
  const gr = d.gio_rieng_chinh_sach;
  const canhGioRieng = (!gr.con_tac_dung && gr.ds.length)
    ? `<p class="dx-canh-bao">${gr.ds.length} chính sách SLA có giờ riêng — không còn tác dụng từ khi có lịch chung.</p>` : "";
  return `<section class="panel">
    <h2 class="panel__head">Giờ làm việc
      <span class="panel__note">một lịch chung cho hạn SLA, câu báo ngoài giờ và quy tắc tự động</span></h2>
    <div class="sla-than">
      <div class="sla-gio-dau">
        <div class="sla-gio-dau__tt">
          <span class="tag ${tt.dang_trong_gio ? "tag--auto" : "tag--assist"}">${
            tt.dang_trong_gio ? "Đang trong giờ làm việc" : "Đang ngoài giờ làm việc"}</span>
          ${!tt.dang_trong_gio && tt.mo_ke_tiep ? `<span class="sla-mo-ta">Mở lại lúc <b>${esc(slaLuc(tt.mo_ke_tiep))}</b></span>` : ""}
          <span class="sla-mo-ta">${nguon}</span>
        </div>
        <div class="sla-tom-tat" data-sla-tom-tat aria-live="polite">${slaVeTomTat(l.tuan, ten, l.bat)}</div>
      </div>
      ${canhGioRieng}
      <div class="sla-gio-2cot">
        <div class="sla-hop">
          <div class="sla-hop__dau">
            <h3 class="subhead">Lịch làm việc trong tuần</h3>
            <label class="field sla-bat"><span>Chế độ áp dụng</span><select data-sla-lich-bat${sua ? "" : " disabled"}>
              <option value="1"${l.bat ? " selected" : ""}>Bật — tính theo giờ mở / đóng cửa</option>
              <option value="0"${l.bat ? "" : " selected"}>Tắt — coi như trực 24/7</option></select></label>
          </div>
          <div class="sla-tuan"><table class="bang sla-tuan__bang">
            <thead><tr><th>Thứ</th><th>Trạng thái</th><th>Mở cửa</th><th>Đóng cửa</th></tr></thead>
            <tbody>${ngay}</tbody></table></div>
          ${sua ? '<div class="rowbtns"><button type="button" class="btn btn--sm btn--ghost" data-sla-chep-t2>Chép giờ Thứ Hai → Thứ Sáu</button></div>' : ""}
          <p class="sla-mo-ta">Giờ Việt Nam. Đặt 23:59 là hết ngày; không hỗ trợ ca qua đêm.</p>
        </div>
        <div class="sla-hop">
          <div class="sla-hop__dau">
            <h3 class="subhead">Ngày nghỉ lễ <span class="tag tag--plain">${l.ngay_nghi.length}</span></h3>
            <p class="sla-mo-ta">Đồng hồ SLA theo giờ làm việc sẽ tạm dừng vào các ngày này.</p>
          </div>
          <ul class="sla-ds-le" data-sla-ds-le>${le || '<li class="empty">Chưa có ngày nghỉ lễ nào.</li>'}</ul>
          ${sua ? `<div class="sla-them-le">
              <div class="sla-them-le__hang">
                <label class="field"><span>Ngày nghỉ</span><input type="date" data-sla-le-moi></label>
                <label class="field"><span>Tên ngày lễ <em class="hint">tuỳ chọn</em></span><input type="text" maxlength="80" data-sla-le-ten-moi placeholder="vd Quốc khánh"></label>
              </div>
              <button type="button" class="btn btn--sm" data-sla-them-le>+ Thêm ngày nghỉ</button>
            </div>` : ""}
        </div>
      </div>
      ${sua ? `<div class="sla-cuoi-bar">
          <div class="rowbtns sla-nut">
            <button type="button" class="btn btn--sm btn--go" data-sla-luu-lich>Lưu giờ làm việc</button>
            ${l.nguon === "csdl" ? '<button type="button" class="btn btn--sm btn--ghost" data-sla-bo-lich>Bỏ lịch, dùng .env</button>' : ""}
            <span class="sla-kq" data-sla-kq-lich aria-live="polite"></span>
          </div>
          <p class="sla-mo-ta">Hội thoại đang chạy giữ hạn cũ; lịch mới áp cho hạn đặt sau khi lưu. Câu báo ngoài giờ và quy tắc tự động đổi ngay (≤ 30 giây).</p>
        </div>` : ""}
    </div>
  </section>`;
}

function slaGomLich(el) {
  const tuan = $$("[data-sla-thu]", el).map((r) => {
    const dong = $("[data-sla-gio-dong]", r);
    return {
      nghi: !$("[data-sla-mo-cua]", r).checked,
      mo: $("[data-sla-gio-mo]", r).value,
      /* Ô giờ của trình duyệt không cho gõ 24:00 — 23:59 nghĩa là hết ngày. */
      dong: dong.value === "23:59" ? "24:00" : dong.value,
    };
  });
  const ngay_nghi = $$("[data-sla-le]", el).map((li) => ({ ngay: li.dataset.slaLe, ten: li.dataset.slaLeTen || "" }));
  return { bat: $("[data-sla-lich-bat]", el).value === "1", tuan, ngay_nghi };
}

/* ---------------- khu 3: cảnh báo ---------------- */

const SLA_KHI_TRE = {
  bao: ["Chỉ báo", "Chuông thông báo tới người phụ trách và quản lý; hội thoại giữ nguyên mức ưu tiên."],
  bao_va_nang_uu_tien: ["Báo + nâng ưu tiên", "Như trên, và hội thoại lên một bậc ưu tiên để nổi lên đầu hàng chờ. Hạn không bị rút thêm."],
};

function slaVeCanhBao(d, suaMt) {
  /* Ngưỡng chung và việc làm khi trễ là khoá `cau_hinh_dong`: ghi cần
     `cau_hinh.sua`, khác quyền của phần còn lại của màn này. */
  const suaCh = coQuyen("cau_hinh.sua");
  const tat = suaCh ? "" : " disabled";
  const khiTre = Object.entries(SLA_KHI_TRE).map(([k, [ten, mo]]) => `<label class="sla-chon">
      <input type="radio" name="sla_khi_tre" value="${esc(k)}" data-sla-khi-tre${k === d.khi_tre ? " checked" : ""}${tat}>
      <span><b>${esc(ten)}</b><span class="sla-mo-ta">${esc(mo)}</span></span></label>`).join("");
  const rieng = d.muc_tieu.map((m) => `<div class="sla-rieng-dong">
      <div class="sla-rieng-dong__ten">
        <b>${esc(m.ten)}</b>
        <span class="sla-mo-ta">Đang áp dụng: ${esc(m.nguong_hieu_luc)}%</span>
      </div>
      <span class="sla-so-donvi">
        <input type="number" min="10" max="95" step="1" class="sla-o-so" data-sla-nguong-mt="${esc(m.ma)}"
          aria-label="Ngưỡng riêng ${esc(m.ten)}" value="${m.nguong_canh_bao == null ? "" : esc(m.nguong_canh_bao)}"
          placeholder="${esc(d.nguong_chung)}"${suaMt ? "" : " disabled"}>
        <span>%</span>
      </span>
    </div>`).join("");
  return `<section class="panel">
    <h2 class="panel__head">Cảnh báo sớm và xử lý khi quá hạn
      <span class="panel__note">gửi qua chuông thông báo tới người phụ trách và quản lý</span></h2>
    <div class="sla-than">
      <div class="sla-cb-2cot">
        <div class="sla-hop">
          <div class="sla-hop__dau">
            <h3 class="subhead">Cảnh báo chung</h3>
            <p class="sla-mo-ta">Áp dụng mặc định cho mọi mục tiêu SLA chưa đặt ngưỡng riêng.</p>
          </div>
          <div class="field">
            <span>Ngưỡng cảnh báo sớm (%) ${slaGoiY("Phần thời gian cho phép đã dùng thì gửi cảnh báo trước. Số nguyên 10–95.")}</span>
            <div class="sla-truot-nhom">
              <input type="range" min="10" max="95" step="1" class="sla-truot" data-sla-nguong-truot
                aria-label="Thanh trượt ngưỡng cảnh báo (%)" value="${esc(d.nguong_chung)}"${tat}>
              <span class="sla-so-donvi">
                <input type="number" min="10" max="95" step="1" class="sla-o-so" data-sla-nguong-chung
                  aria-label="Ngưỡng cảnh báo (%)" value="${esc(d.nguong_chung)}"${tat}>
                <span>%</span>
              </span>
            </div>
          </div>
          <p class="sla-vd" data-sla-vd-nguong><b>Ví dụ:</b> ${esc(slaVdNguong(d.nguong_chung))}</p>
          <fieldset class="sla-khi-tre"><legend>Xử lý khi quá hạn</legend>${khiTre}</fieldset>
          <div class="sla-hop__cuoi">
            ${suaCh ? `<div class="rowbtns sla-nut"><button type="button" class="btn btn--sm btn--go" data-sla-luu-canh-bao>Lưu cảnh báo chung</button>
              <span class="sla-kq" data-sla-kq-cb aria-live="polite"></span></div>`
              : '<p class="sla-mo-ta">Cần quyền <b>cau_hinh.sua</b> để đổi ngưỡng chung và xử lý khi quá hạn.</p>'}
          </div>
        </div>
        <div class="sla-hop">
          <div class="sla-hop__dau">
            <h3 class="subhead">Ngưỡng riêng từng mục tiêu</h3>
            <p class="sla-mo-ta">Tuỳ chọn — để trống để dùng theo ngưỡng chung (${esc(d.nguong_chung)}%).</p>
          </div>
          <div class="sla-rieng-ds">${rieng}</div>
          <div class="sla-hop__cuoi">
            ${suaMt ? `<div class="rowbtns sla-nut"><button type="button" class="btn btn--sm" data-sla-luu-nguong-mt>Lưu ngưỡng riêng</button>
              <span class="sla-kq" data-sla-kq-nguong aria-live="polite"></span></div>`
              : '<p class="sla-mo-ta">Cần quyền <b>dinh_tuyen.sua</b> để đổi ngưỡng riêng từng mục tiêu.</p>'}
          </div>
        </div>
      </div>
      <details class="nang-cao sla-nang-cao">
        <summary>Nâng cao — khoá cấu hình kỹ thuật (SLA_NGUONG_CANH_BAO, SLA_KHI_TRE)</summary>
        <div data-sla-nang-cao></div>
      </details>
    </div>
  </section>`;
}

function slaVdNguong(n) {
  const v = Number(n);
  if (!(v >= 10 && v <= 95)) return "nhập số nguyên từ 10 tới 95.";
  const so = (x) => (Math.round(x * 100) / 100).toLocaleString("vi-VN");
  return `${v}% với hạn phản hồi 15 phút → báo khi đã qua ${so(15 * v / 100)} phút; hạn 1 ngày → báo khi đã qua ${so(24 * v / 100)} giờ.`;
}

/* ---------------- khung bốn khu ---------------- */

/* Trông như `.modeswitch` nhưng KHÔNG mang class `.modeswitch__opt`:
   `applyRuntime()` (01-nen.js) quét MỌI `.modeswitch__opt` trong trang mỗi
   nhịp làm mới — gỡ `is-on` khỏi nút không có `data-mode`, và khoá hết
   khi agent bị ngắt. Mượn class ấy là thanh chọn khu mất đánh dấu sau 6
   giây, và bị khoá chết đúng lúc người quản trị ngắt AI. */
function slaVeKhu(khu) {
  return `<div class="sla-khu" role="tablist" aria-label="Phần cấu hình SLA">${SLA_KHU.map(([ma, ten]) =>
    `<button type="button" role="tab" class="sla-khu__nut${ma === khu ? " is-on" : ""}" data-sla-khu="${ma}"
      aria-selected="${ma === khu}">${esc(ten)}</button>`).join("")}</div>`;
}

function slaDoiKhu(el, khu) {
  $$("[data-sla-o]", el).forEach((o) => { o.hidden = o.dataset.slaO !== khu; });
  $$(".sla-khu [data-sla-khu]", el).forEach((b) => {
    const on = b.dataset.slaKhu === khu;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
}

async function ganSla(el) {
  const sua = coQuyen("dinh_tuyen.sua");
  let khu = "muc-tieu";
  let d = null;
  /* Ô khoá kỹ thuật `#api-nhom-sla` là nội dung TĨNH của index.html, nằm
     ngoài phần mô-đun thay (13-cau-hinh.js vẽ nó). Dời cả khối vào phần
     "Nâng cao" của khu Cảnh báo; giữ tham chiếu để mỗi lần dựng lại không
     xoá mất nó — và không mất chữ ai đó đang gõ trong đó. */
  const khoiKyThuat = document.getElementById("api-nhom-sla")?.closest("section.panel");
  const ve = async () => {
    let cs = [], kenh = [];
    try {
      d = await api("/sla/cau-hinh");
    } catch (e) {
      el.innerHTML = `<p class="empty">Không tải được cấu hình SLA: ${esc(e.message)}</p>`;
      return;
    }
    try { cs = (await api("/routing")).sla_policies || []; } catch { cs = []; }
    try { kenh = await api("/channel-accounts") || []; } catch { kenh = []; }
    if (khoiKyThuat && el.contains(khoiKyThuat)) khoiKyThuat.remove();
    el.innerHTML = slaVeKhu(khu)
      + `<div data-sla-o="muc-tieu" role="tabpanel">${slaVeMucTieu(d, sua) + slaVeChinhSach(cs, kenh, d.gio_rieng_chinh_sach, sua)}</div>`
      + `<div data-sla-o="gio" role="tabpanel">${slaVeLich(d, sua)}</div>`
      + `<div data-sla-o="canh-bao" role="tabpanel">${slaVeCanhBao(d, sua)}</div>`
      + `<div data-sla-o="thu-tinh" role="tabpanel">${slaVeThuTinh(kenh) + slaVeThuTu(d, cs)}</div>`;
    if (khoiKyThuat) $("[data-sla-nang-cao]", el)?.append(khoiKyThuat);
    slaDoiKhu(el, khu);
    /* Ô ngưỡng chung / khi trễ (`#api-nhom-sla`) nằm NGOÀI phần bị thay
       (index.html) — vòng làm mới không nạp nó khi mô-đun đã gắn, nên nạp ở đây. */
    try { await loadCaiDatApi(); } catch (e) { toast(e.message, true); }
  };
  const ketQua = (sel, chu, loi = false) => {
    const o = el.querySelector(sel);
    if (o) { o.textContent = chu; o.classList.toggle("is-loi", loi); }
  };
  /* Một nút gửi `PUT /sla/muc-tieu` với phần của khu mình; phần kia lấy
     từ bản máy chủ vừa trả (`d`), không đọc ô của khu khác. */
  const luuMucTieu = async (lay, sel, chuOk) => {
    const muc_tieu = d.muc_tieu.map((m) => ({ ma: m.ma, che_do: m.che_do, nguong_canh_bao: m.nguong_canh_bao, ...lay(m) }));
    try {
      await api("/sla/muc-tieu", { method: "PUT", body: JSON.stringify({ muc_tieu }) });
      toast(chuOk);
      await ve();
    } catch (err) { ketQua(sel, err.message, true); }
  };

  el.addEventListener("input", (e) => {
    if (e.target.closest("[data-sla-thu]") || e.target.closest("[data-sla-lich-bat]")) {
      const l = slaGomLich(el);
      $("[data-sla-tom-tat]", el).innerHTML = slaVeTomTat(l.tuan, d.lich.tuan.map((x) => x.thu), l.bat);
    } else if (e.target.closest("[data-sla-nguong-truot]")) {
      const v = e.target.value;
      const so = $("[data-sla-nguong-chung]", el);
      if (so) so.value = v;
      $("[data-sla-vd-nguong]", el).innerHTML = `<b>Ví dụ:</b> ${esc(slaVdNguong(v))}`;
    } else if (e.target.closest("[data-sla-nguong-chung]")) {
      const v = e.target.value;
      const tr = $("[data-sla-nguong-truot]", el);
      if (tr && Number(v) >= 10 && Number(v) <= 95) tr.value = v;
      $("[data-sla-vd-nguong]", el).innerHTML = `<b>Ví dụ:</b> ${esc(slaVdNguong(v))}`;
    }
  });
  /* Ô chọn và ô tick phát `change`, không phải lúc nào cũng `input`. */
  el.addEventListener("change", (e) => {
    const cd = e.target.closest("[data-sla-che-do]");
    if (cd) {
      cd.title = `${SLA_CHE_DO_GIAI_THICH[cd.value] || ""} (chưa lưu)`;
    }
    const moCua = e.target.closest("[data-sla-mo-cua]");
    if (moCua) {
      const chu = moCua.closest(".sla-o-mo")?.querySelector(".sla-o-mo__chu");
      if (chu) chu.textContent = moCua.checked ? "Mở" : "Nghỉ";
    }
    if (moCua || e.target.closest("[data-sla-lich-bat]")) {
      e.target.dispatchEvent(new Event("input", { bubbles: true }));
    }
  });

  if (!window._slaTipDocBound) {
    window._slaTipDocBound = true;
    const dongHetTip = (tru = null) => {
      document.querySelectorAll(".sla-tip-boc.is-open").forEach((b) => {
        if (b !== tru) {
          b.classList.remove("is-open");
          b.querySelector("[data-sla-tip]")?.setAttribute("aria-expanded", "false");
        }
      });
    };
    document.addEventListener("click", (ev) => {
      const nut = ev.target.closest("[data-sla-tip]");
      if (nut) {
        ev.preventDefault();
        const boc = nut.closest(".sla-tip-boc");
        const dangMo = boc.classList.contains("is-open");
        dongHetTip(boc);
        boc.classList.toggle("is-open", !dangMo);
        nut.setAttribute("aria-expanded", dangMo ? "false" : "true");
        return;
      }
      if (!ev.target.closest(".sla-tip-boc")) dongHetTip();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") dongHetTip();
    });
  }

  el.addEventListener("click", async (e) => {
    const nutKhu = e.target.closest("[data-sla-khu]");
    if (nutKhu) {
      khu = nutKhu.dataset.slaKhu;
      slaDoiKhu(el, khu);
      return;
    }
    if (e.target.closest("[data-sla-mo-them-cs]")) {
      const det = $("[data-sla-them-cs]", el);
      if (det) {
        det.open = true;
        det.scrollIntoView({ behavior: "smooth", block: "nearest" });
        det.querySelector("select, input")?.focus();
      }
      return;
    }
    if (e.target.closest("[data-sla-luu-mt]")) {
      const chon = Object.fromEntries($$("[data-sla-mt]", el).map((r) => [r.dataset.slaMt, $("[data-sla-che-do]", r).value]));
      await luuMucTieu((m) => ({ che_do: chon[m.ma] || m.che_do }), "[data-sla-kq-mt]", "Đã lưu đồng hồ của mục tiêu SLA.");
    } else if (e.target.closest("[data-sla-luu-nguong-mt]")) {
      const nguong = Object.fromEntries($$("[data-sla-nguong-mt]", el).map((o) =>
        [o.dataset.slaNguongMt, o.value === "" ? null : Number(o.value)]));
      await luuMucTieu((m) => ({ nguong_canh_bao: nguong[m.ma] ?? null }), "[data-sla-kq-nguong]", "Đã lưu ngưỡng riêng.");
    } else if (e.target.closest("[data-sla-luu-canh-bao]")) {
      await slaLuuCanhBao(el, d, ketQua, ve);
    } else if (e.target.closest("[data-sla-chep-t2]")) {
      const hang = $$("[data-sla-thu]", el);
      const t2 = hang[0];
      const moT2 = $("[data-sla-mo-cua]", t2).checked;
      for (const r of hang.slice(1, 5)) {
        $("[data-sla-mo-cua]", r).checked = moT2;
        const chu = r.querySelector(".sla-o-mo__chu");
        if (chu) chu.textContent = moT2 ? "Mở" : "Nghỉ";
        $("[data-sla-gio-mo]", r).value = $("[data-sla-gio-mo]", t2).value;
        $("[data-sla-gio-dong]", r).value = $("[data-sla-gio-dong]", t2).value;
      }
      t2.dispatchEvent(new Event("input", { bubbles: true }));
      ketQua("[data-sla-kq-lich]", "Đã chép — bấm Lưu để có hiệu lực.");
    } else if (e.target.closest("[data-sla-them-le]")) {
      const ngay = $("[data-sla-le-moi]", el).value;
      if (!ngay) { ketQua("[data-sla-kq-lich]", "Chọn ngày trước khi thêm.", true); return; }
      if ($(`[data-sla-le="${CSS.escape(ngay)}"]`, el)) { ketQua("[data-sla-kq-lich]", "Ngày ấy đã có.", true); return; }
      const ul = $("[data-sla-ds-le]", el);
      $(".empty", ul)?.remove();
      const tam = document.createElement("ul");
      tam.innerHTML = slaVeNgayLe({ ngay, ten: $("[data-sla-le-ten-moi]", el).value.trim() }, true, slaHomNay(), true);
      const li = tam.firstElementChild;
      /* Chèn đúng thứ tự ngày — danh sách lễ đọc từ trên xuống như lịch. */
      const sau = $$("[data-sla-le]", ul).find((x) => x.dataset.slaLe > ngay);
      ul.insertBefore(li, sau || null);
      $("[data-sla-le-moi]", el).value = "";
      $("[data-sla-le-ten-moi]", el).value = "";
      ketQua("[data-sla-kq-lich]", "Đã thêm vào danh sách — bấm Lưu để có hiệu lực.");
    } else if (e.target.closest("[data-sla-bo-le]")) {
      e.target.closest("li")?.remove();
      ketQua("[data-sla-kq-lich]", "Đã bỏ khỏi danh sách — bấm Lưu để có hiệu lực.");
    } else if (e.target.closest("[data-sla-luu-lich]")) {
      try {
        await api("/sla/lich-lam-viec", { method: "PUT", body: JSON.stringify(slaGomLich(el)) });
        toast("Đã lưu giờ làm việc.");
        await ve();
      } catch (err) { ketQua("[data-sla-kq-lich]", err.message, true); }
    } else if (e.target.closest("[data-sla-bo-lich]")) {
      const ok = await hoiHop({
        tieu_de: "Bỏ lịch làm việc trên dashboard?",
        phu: "Mọi nơi quay về giờ trong .env (cùng một khung cho mọi ngày, không ngày lễ).",
        nut: "Bỏ lịch", nguy_hiem: true,
      });
      if (!ok) return;
      try {
        await api("/sla/lich-lam-viec", { method: "DELETE" });
        toast("Đã bỏ lịch — đang dùng .env.");
        await ve();
      } catch (err) { ketQua("[data-sla-kq-lich]", err.message, true); }
    }
  });

  el.addEventListener("submit", async (e) => {
    const thu = e.target.closest("[data-sla-form-thu]");
    if (thu) { e.preventDefault(); await slaThuTinh(thu, el); return; }
    const f = e.target.closest("[data-sla-form-cs]");
    if (!f) return;
    e.preventDefault();
    const v = Object.fromEntries(new FormData(f).entries());
    /* Không gửi `business_hours`: máy chủ giữ giờ riêng đang lưu (nếu có).
       Ô phút chuyển giao trống = null: chính sách không đặt mục tiêu ấy. */
    const than = {
      account_id: v.account_id || null, priority: v.priority,
      first_response_minutes: Number(v.first_response_minutes),
      handover_response_minutes: v.handover_response_minutes === "" ? null : Number(v.handover_response_minutes),
      resolution_minutes: Number(v.resolution_minutes), active: true,
    };
    const nut = f.querySelector("button[type=submit]");
    nut.disabled = true;
    try {
      await api("/routing/sla-policies", { method: "PUT", body: JSON.stringify(than) });
      toast("Đã lưu thời hạn SLA.");
      await ve();
    } catch (err) { toast(err.message, true); } finally { nut.disabled = false; }
  });

  /* Lần đầu tab hiện, `veTab` vừa gắn mô-đun vừa phát `tab:hien` — gộp
     hai lời gọi trùng nhau thành một lần tải. */
  let dangVe = null;
  const veMot = () => {
    if (!dangVe) dangVe = ve().finally(() => { dangVe = null; });
    return dangVe;
  };
  el.addEventListener("tab:hien", () => { veMot(); });
  await veMot();
}

/* Lưu ngưỡng chung và việc làm khi trễ qua đúng đường của Cài đặt API —
   chỉ khoá nào ĐÃ ĐỔI, để nhật ký cấu hình không ghi một lần "đổi" giả. */
async function slaLuuCanhBao(el, d, ketQua, ve) {
  const nguong = $("[data-sla-nguong-chung]", el).value.trim();
  const khiTre = $("[data-sla-khi-tre]:checked", el)?.value || d.khi_tre;
  const doi = {};
  if (nguong !== String(d.nguong_chung)) doi.SLA_NGUONG_CANH_BAO = nguong;
  if (khiTre !== d.khi_tre) doi.SLA_KHI_TRE = khiTre;
  if (!Object.keys(doi).length) { ketQua("[data-sla-kq-cb]", "Chưa đổi gì để lưu."); return; }
  try {
    for (const [khoa, gia_tri] of Object.entries(doi)) {
      await api(`/cai-dat-api/${khoa}`, { method: "PUT", body: JSON.stringify({ gia_tri }) });
    }
    toast("Đã lưu cảnh báo SLA — có hiệu lực ở vòng canh kế tiếp.");
    await ve();
  } catch (err) { ketQua("[data-sla-kq-cb]", err.message, true); }
}

window.GAN_TAB["cc-sla"] = (el) => ganSla(el);
/* ---------------- SLA → khu "Thứ tự áp dụng & Thử tính" (UX-15-03) ----------------
 *
 * Bốn nguồn cấu hình cùng quyết định MỘT hạn: lịch (dashboard → .env), đồng
 * hồ của mục tiêu (dashboard → .env), số phút (kênh × mức, lui về "mọi
 * kênh" / mức "thường"), giờ riêng của chính sách (chỉ khi chưa có lịch).
 * Đọc riêng từng khối thì không ai đoán được hạn thật — nên khu này nói
 * thứ tự ấy ra, kèm trạng thái ĐANG dùng nguồn nào, và cho thử một tình huống.
 *
 * Máy tính KHÔNG tính gì ở đây: nó gọi `/api/sla/xem-truoc-han`, nơi máy chủ
 * chạy chính biểu thức SQL đặt hạn thật. Chép công thức lịch sang JS là có
 * hai bản, và bản ở màn hình là bản không ai kiểm.
 */

function slaVeThuTu(d, cs) {
  const l = d.lich;
  const coLich = l.nguon === "csdl";
  const dongHo = d.muc_tieu.map((m) => `${esc(m.ten)}: <b>${esc(d.che_do[m.che_do] || m.che_do)}</b>`
    + ` <i>(${esc(slaNguon(m.nguon_che_do))})</i>`).join(" · ");
  const coKenhRieng = cs.some((p) => p.account_id);
  const dang = (chu) => `<span class="tag tag--auto">${chu}</span>`;
  const muc = [
    ["Giờ mở cửa", `Lịch lưu ở khu <b>Giờ làm việc</b> → nếu chưa lưu thì <code>.env</code> (GIO_LAM_VIEC_*).
      Tắt "tính theo giờ mở cửa" = mọi đồng hồ chạy 24/7.`,
      dang(coLich ? (l.bat ? "đang dùng lịch dashboard" : "lịch dashboard đang TẮT — trực 24/7") : "đang dùng .env")],
    ["Đồng hồ của từng mục tiêu", `Chọn ở khu <b>Mục tiêu &amp; Thời hạn</b> → nếu chưa chọn thì
      <code>.env</code> SLA_THEO_GIO_LAM_VIEC (một công tắc cho cả ba).`, `<span class="sla-mo-ta">${dongHo}</span>`],
    ["Số phút cho phép", `Chính sách của <b>đúng kênh</b> thắng chính sách <b>mọi kênh</b>; <b>đúng mức ưu tiên</b>
      thắng mức <b>thường</b> (thiếu mức ấy thì dùng mức thường). Không có chính sách nào → hội thoại không có hạn.`,
      dang(`${cs.length} chính sách${coKenhRieng ? ", có chính sách riêng theo kênh" : ""}`)],
    ["Giờ riêng của một chính sách", `Chỉ còn tác dụng khi <b>chưa</b> lưu lịch trên dashboard. Đã có lịch chung thì
      lịch chung là nguồn duy nhất.`,
      dang(d.gio_rieng_chinh_sach.con_tac_dung ? "đang có tác dụng" : "không còn tác dụng")],
    ["Ngưỡng cảnh báo", "Ngưỡng riêng của mục tiêu → ngưỡng chung → 80%.",
      dang(`chung ${esc(d.nguong_chung)}%`)],
    ["Khi nào áp dụng", `Hội thoại mới bắt đầu ở mức <b>thường</b>. Đổi ưu tiên chỉ <b>rút ngắn</b> hạn đang chạy
      (tính từ lúc đổi). Lịch và số phút mới áp cho hạn đặt SAU khi lưu — hội thoại đang chạy giữ hạn cũ.`, ""],
  ];
  return `<details class="panel nang-cao sla-thu-tu-gop">
    <summary class="panel__head sla-thu-tu-gop__dau">
      <span>Thứ tự áp dụng cấu hình SLA
        <span class="panel__note">6 quy tắc ưu tiên — bấm để xem chi tiết nguồn đang dùng</span></span>
    </summary>
    <ol class="sla-thu-tu">${muc.map(([ten, mo, tt]) => `<li>
      <div class="sla-thu-tu__dau"><b>${ten}</b> ${tt}</div>
      <p class="sla-mo-ta">${mo}</p></li>`).join("")}</ol>
  </details>`;
}

function slaGioVNHienTai() {
  /* Ô datetime-local không có múi giờ; máy chủ đọc nó là giờ Việt Nam —
     nên giá trị mặc định cũng phải là giờ VN, dù máy người xem đặt múi khác. */
  return new Date(Date.now() + 7 * 3600e3).toISOString().slice(0, 16);
}

function slaVeThuTinh(kenh) {
  const oKenh = '<option value="">mọi kênh (chính sách chung)</option>' + kenh.map((k) =>
    `<option value="${esc(k.id)}">${esc(k.display_name || k.channel)}</option>`).join("");
  return `<section class="panel">
    <h2 class="panel__head">Thử tính thời hạn SLA
      <span class="panel__note">tính bằng đúng phép tính đặt hạn thật trên máy chủ — không lưu dữ liệu</span></h2>
    <form class="form sla-thu-form" data-sla-form-thu>
      <div class="sla-thu-hang">
        <label class="field"><span>Kênh</span><select name="account_id">${oKenh}</select></label>
        <label class="field"><span>Mức ưu tiên</span><select name="uu_tien">${Object.entries(SLA_UU_TIEN).map(([k, v]) =>
    `<option value="${k}">${v}</option>`).join("")}</select></label>
        <label class="field"><span>Thời điểm bắt đầu (giờ VN)</span>
          <input type="datetime-local" name="bat_dau" value="${slaGioVNHienTai()}" required></label>
        <button type="submit" class="btn btn--primary sla-thu-nut">Tính hạn</button>
      </div>
    </form>
    <div class="sla-thu-kq" data-sla-kq-thu aria-live="polite">
      <div class="sla-thu-goi-y">
        <p class="sla-mo-ta">Chọn kênh, mức ưu tiên và thời điểm bắt đầu, rồi bấm <b>Tính hạn</b> để xem mốc hạn và thời điểm cảnh báo sớm. Thử một giờ tối thứ Bảy để thấy đồng hồ "giờ làm việc" dừng qua Chủ nhật.</p>
      </div>
    </div>
  </section>`;
}

function slaVeKetQuaThu(r) {
  const cs = r.chinh_sach;
  if (!cs) {
    return `<p class="dx-canh-bao">Không có chính sách SLA nào áp cho kênh và mức này — hội thoại sẽ <b>không có hạn</b>.
      Thêm thời hạn ở khu Mục tiêu &amp; Thời hạn.</p>`;
  }
  const nguon = `Áp chính sách <b>${cs.pham_vi === "kenh" ? "riêng của kênh" : "mọi kênh"}</b>, mức
    <b>${esc(SLA_UU_TIEN[cs.muc] || cs.muc)}</b>${cs.lui_ve_thuong
      ? ` <span class="tag tag--assist">không có mức ${esc(SLA_UU_TIEN[r.uu_tien] || r.uu_tien)} → dùng mức thường</span>` : ""}.`;
  const gr = cs.gio_rieng
    ? `<p class="sla-mo-ta">Chính sách có giờ riêng ${esc(cs.gio_rieng.bat_dau)}h–${esc(cs.gio_rieng.ket_thuc)}h —
      ${cs.gio_rieng_co_tac_dung ? "ĐANG áp thay lịch .env." : "không áp vì đã có lịch chung."}</p>` : "";
  const the = r.muc_tieu.map((m) => `<div class="sla-kq-the">
      <div class="sla-kq-the__dau">
        <b>${esc(m.ten)}</b>
        <span class="tag tag--plain">${m.che_do === "gio_lam_viec" ? "Giờ làm việc" : "24/7"}</span>
      </div>
      <div class="sla-kq-the__han">${m.han_chu ? esc(m.han_chu) : "Không đặt hạn"}</div>
      <dl class="sla-kq-the__meta">
        <div><dt>Cho phép</dt><dd>${m.phut ? esc(slaPhut(m.phut)) : "không đặt"}</dd></div>
        <div><dt>Chờ thực tế</dt><dd>${m.cho_thuc_phut == null ? "—" : esc(slaPhut(m.cho_thuc_phut))}</dd></div>
        <div><dt>Cảnh báo sớm</dt><dd>${m.canh_bao_sau_phut == null ? "—"
      : `sau ${esc(slaPhut(m.canh_bao_sau_phut))} (${esc(m.nguong_phan_tram)}%)`}</dd></div>
      </dl>
      <p class="sla-mo-ta">${esc(m.tu)}</p>
    </div>`).join("");
  return `<div class="sla-thu-tomtat">
      <div class="sla-thu-tomtat__hang">
        <span>Bắt đầu: <b>${esc(r.bat_dau_chu)}</b></span>
        <span class="tag ${r.lich.dang_mo_luc_bat_dau ? "tag--auto" : "tag--assist"}">${r.lich.dang_mo_luc_bat_dau ? "Trong giờ làm việc" : "Ngoài giờ làm việc"}</span>
      </div>
      <p class="sla-mo-ta">${nguon}</p>${gr}
    </div>
    <div class="sla-kq-luoi">${the}</div>
    <p class="sla-mo-ta">"Chờ thực tế" là thời gian đồng hồ treo tường từ lúc bắt đầu tới hạn — dài hơn thời gian cho phép khi đồng hồ SLA dừng ngoài giờ.</p>`;
}

async function slaThuTinh(f, el) {
  const v = Object.fromEntries(new FormData(f).entries());
  const q = new URLSearchParams({ uu_tien: v.uu_tien, bat_dau: v.bat_dau });
  if (v.account_id) q.set("account_id", v.account_id);
  const o = $("[data-sla-kq-thu]", el);
  const nut = f.querySelector("button[type=submit]");
  nut.disabled = true;
  o.innerHTML = '<p class="sla-mo-ta">Đang tính…</p>';
  try {
    o.innerHTML = slaVeKetQuaThu(await api(`/sla/xem-truoc-han?${q}`));
  } catch (err) {
    o.innerHTML = `<p class="dx-canh-bao">Không tính được: ${esc(err.message)}</p>`;
  } finally { nut.disabled = false; }
}
/* ---------------- Nhật ký hoạt động (phiếu việc mục 18 · BA-NK-01) ----------------
 *
 * Cài đặt & Quản trị → Hệ thống & Nhật ký → tab "Nhật ký hoạt động".
 * Hai tab con:
 *   · "Sự kiện" — 4 chế độ phân loại độc lập (Tất cả / Nghiệp vụ / Vận hành /
 *     Kỹ thuật), thanh công cụ 1 hàng (Tìm kiếm + Popover Bộ lọc + Xuất CSV),
 *     bảng dữ liệu 5 cột và ngăn chi tiết chỉ đọc.
 *   · "Đề xuất của AI & phê duyệt" — giữ nguyên theo phạm vi BA-NK-01.
 *
 * Mọi chữ hiện ở đây đã được máy chủ làm sạch (`lam_sach`); lớp hiển thị chỉ
 * Việt hoá thêm các mã kỹ thuật (`dang_lam`, `zalo_personal`, `active`,
 * `status_recovery`…) mà KHÔNG sửa dữ liệu gốc trong `chi_tiet`.
 *
 * Cuối tệp: mục "Nhật ký hội thoại" (`veNhatKyHoiThoai`, gọi từ 19-trach-nhiem.js).
 */

/* Bốn chế độ phân loại độc lập — `muc_do` gửi thẳng lên máy chủ (lọc SQL trước
 * LIMIT; máy chủ tự giữ lại mọi dòng `trang_thai = 'su_co'` ở mọi chế độ).
 * Dùng lớp riêng `.nk-hien__opt` để không bị khoá theo công tắc chế độ AI ở 01-nen.js. */
const NK_HIEN = [
  { ma: "tat_ca", nhan: "Tất cả", muc: "" },
  { ma: "nghiep_vu", nhan: "Nghiệp vụ", muc: "nghiep_vu" },
  { ma: "van_hanh", nhan: "Vận hành", muc: "van_hanh" },
  { ma: "ky_thuat", nhan: "Kỹ thuật", muc: "ky_thuat" },
];

const NK_LOAI_LK = {
  hoi_thoai: "Hội thoại", don_hang: "Đơn hàng", cong_viec: "Công việc",
  nhan_vien: "Nhân viên", tai_khoan_kenh: "Tài khoản kênh",
};

const NK_LOAI_DOI_TUONG = Object.entries({
  ...NK_LOAI_LK, san_pham: "Sản phẩm / Kho", vai_tro: "Vai trò",
}).map(([ma, nhan]) => ({ ma, nhan }));

/* Bảng Việt hoá mã kỹ thuật tại lớp hiển thị — tự chủ trong module, KHÔNG sửa `chi_tiet`. */
const NK_MA_VIET = {
  moi: "Mới", dang_lam: "Đang làm", xong: "Hoàn thành", huy: "Đã hủy", da_huy: "Đã hủy",
  qua_han: "Quá hạn", can_xu_ly: "Cần xử lý", cho_duyet: "Chờ duyệt", da_chot: "Đã chốt",
  cho_dong_bo: "Chờ đồng bộ kho", da_giao: "Đã giao",
  zalo_personal: "Zalo cá nhân", zalo_oa: "Zalo OA", facebook: "Facebook", messenger: "Messenger",
  instagram: "Instagram", webchat: "Webchat", whatsapp: "WhatsApp", telegram: "Telegram",
  active: "Đang hoạt động", inactive: "Không hoạt động", disabled: "Đã tắt", pending: "Chờ kết nối",
  degraded: "Kết nối gián đoạn", reauth_required: "Cần xác thực lại", connected: "Đã kết nối", disconnected: "Mất kết nối",
  status_recovery: "Khôi phục trạng thái", manual_reconnect: "Kết nối lại thủ công", manual: "Thủ công",
  health_check: "Kiểm tra sức khỏe", healthcheck: "Kiểm tra sức khỏe", qr_login: "Quét mã QR", qr: "Quét mã QR", oauth: "Xác thực OAuth",
  thanh_cong: "Thành công", success: "Thành công", that_bai: "Thất bại", failed: "Thất bại",
  loi: "Lỗi", error: "Lỗi", hong: "Đang lỗi", canh_bao: "Cảnh báo", tot: "Bình thường",
  ready_to_pick: "Chờ lấy hàng", delivering: "Đang giao", delivered: "Đã giao", delivery_failed: "Giao thất bại",
  returning: "Đang hoàn hàng", returned: "Đã hoàn về", cancelled: "Đã hủy vận đơn",
  sending: "Đang gửi hãng", confirmed: "Đã xác nhận", rejected: "Hãng từ chối",
  unknown_timeout: "Chờ đối soát", reconciling: "Đang đối soát", reconciled: "Đã đối soát",
  manual_required: "Cần xác nhận thủ công", not_sent: "Chưa gửi hãng",
  synced: "Đã đồng bộ ERP", retry: "Đang thử lại", dead: "Lỗi đồng bộ", skipped_cancelled: "Bỏ qua do đơn đã hủy",
  open: "Đang mở", resolved: "Đã giải quyết", escalated: "Chuyển nhân viên",
  human: "Nhân viên phụ trách", auto: "AI tự trả lời", assist: "AI soạn nháp chờ duyệt",
};

const NK_PAREN_EN_RE = /\s*\((?:active|inactive|pending|degraded|reauth_required|disabled|connected|disconnected|failed|error|success)\)/gi;
const NK_UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const NK_MA_KEYS_RE = new RegExp(
  "\\b(" + Object.keys(NK_MA_VIET).filter((k) => k.includes("_") || k.length >= 4).join("|") + ")\\b", "gi"
);
const NK_FMT_GIO = (() => {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Ho_Chi_Minh", day: "2-digit", month: "2-digit", year: "numeric",
      hour: "2-digit", minute: "2-digit", hour12: false,
    });
  } catch { return null; }
})();

const NK_ICON_LOC = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>';
const NK_ICON_CSV = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>';

const nk = {
  loc: {}, conTro: [], trangNay: null, danhMuc: null, moId: null, xem: "su_kien",
  el: null, hien: "tat_ca", gom: true, moLoc: false, reqSeq: 0, timTimer: null, quayVe: null,
};

function nkCo(q) { return !!(state.toiQuyen && state.toiQuyen.has(q)); }

function nkNhanMuc(ma, duPhong) {
  const x = NK_HIEN.find((i) => i.ma === ma && i.muc);
  return x ? x.nhan : (duPhong || "Kỹ thuật");
}

/* Định dạng thống nhất `dd/mm/yyyy HH:mm` theo múi giờ Việt Nam. */
function nkGio(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  if (NK_FMT_GIO) {
    const p = {};
    NK_FMT_GIO.formatToParts(d).forEach((x) => { p[x.type] = x.value; });
    return `${p.day}/${p.month}/${p.year} ${p.hour === "24" ? "00" : p.hour}:${p.minute}`;
  }
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function nkGioNgan(iso) { return iso ? (typeof gioTin === "function" ? gioTin(iso) : clock(iso)) : ""; }

function nkNgan(id) { return id ? String(id).slice(0, 8) : ""; }

/* Người thực hiện: `gon=true` cho cột bảng (hiện tên nhân viên khi có), `gon=false` cho chi tiết. */
function nkTacNhan(b, gon = false) {
  const t = b.tac_nhan || {};
  if (t.loai === "nhan_vien") return gon ? (t.ten || "Nhân viên") : (t.ten ? `Nhân viên · ${t.ten}` : "Nhân viên");
  if (t.loai === "ai") return t.ten ? `AI · ${t.ten}` : "AI";
  return t.ten ? (gon ? `Hệ thống (${t.ten})` : `Hệ thống · ${t.ten}`) : "Hệ thống";
}

function nkVietHoaDon(val) {
  const k = String(val || "").trim().toLowerCase();
  return Object.prototype.hasOwnProperty.call(NK_MA_VIET, k) ? NK_MA_VIET[k] : val;
}

/* Việt hoá mã kỹ thuật tại lớp hiển thị; bảo toàn mã đơn, định danh, tiêu đề, ghi chú. */
function nkVietHoaChuoi(raw) {
  if (!raw) return "";
  const s = String(raw).replace(NK_PAREN_EN_RE, "").trim();
  if (!s) return "";
  const phan = s.split(/\s*·\s*/).map((seg) => {
    const m = seg.match(/^([^:]+:\s*)(.+)$/);
    if (!m) return nkVietHoaDon(seg);
    const khoa = m[1].replace(":", "").trim().toLowerCase();
    if (khoa === "mã đơn" || khoa === "định danh" || khoa === "tiêu đề" || khoa === "ghi chú") return seg;
    const phai = m[2].trim();
    if (phai.includes("→")) return m[1] + phai.split(/\s*→\s*/).map(nkVietHoaDon).join(" → ");
    const daDich = nkVietHoaDon(phai);
    return m[1] + (daDich !== phai ? daDich : phai.replace(NK_MA_KEYS_RE, nkVietHoaDon));
  });
  if (phan.length === 1) {
    const mTt = phan[0].match(/^trạng thái:\s*(.+)$/i);
    if (mTt) return mTt[1].trim();
  }
  return phan.join(" · ");
}

function nkKetQuaHienThi(b, rawKetQua) {
  const tt = b.trang_thai || {};
  const daViet = nkVietHoaChuoi(rawKetQua != null ? rawKetQua : (b.ket_qua || ""));
  if (tt.ma === "su_co") {
    if (!daViet) return tt.nhan || "Đã đánh dấu sự cố";
    return /sự cố/i.test(daViet) ? daViet : `Sự cố · ${daViet}`;
  }
  return daViet || tt.nhan || "Chưa rõ";
}

function nkKetQuaTone(b, chuHienThi) {
  const tt = (b.trang_thai || {}).ma;
  if (tt === "su_co" || tt === "loi") return "err";
  if (tt === "cho_duyet" || tt === "chuyen_nguoi") return "warn";
  const thap = String(chuHienThi || "").toLowerCase();
  if (thap === "chưa rõ" || thap === "đang làm" || thap === "mới" || thap === "chờ xử lý") return "muted";
  if (tt === "thanh_cong" && (thap === "thành công" || thap === "đang hoạt động" || thap === "hoàn thành" || thap === "đã kết nối")) return "ok";
  return "plain";
}

function nkIso(v) {
  if (!v) return "";
  const d = new Date(v);
  return isNaN(d) ? "" : d.toISOString();
}

function nkMucDo() { return (NK_HIEN.find((x) => x.ma === nk.hien) || NK_HIEN[0]).muc; }

/* `*_o` là giá trị ô nhập (để vẽ lại form), không phải tham số lọc. */
function nkChuoiLoc(them = {}) {
  const p = new URLSearchParams();
  const l = { ...nk.loc, muc_do: nkMucDo(), gom: nk.gom ? "true" : "", ...them };
  for (const [k, v] of Object.entries(l)) {
    if (v !== "" && v != null && !k.endsWith("_o") && k !== "kind_nhan") p.set(k, v);
  }
  return p.toString();
}

async function nkDiToi(lk) {
  if (lk.loai === "nhan_vien") { doiMan("ns-nhan-vien"); return; }
  if (typeof diToiLienKet === "function") await diToiLienKet(lk);
}

/* Đối tượng bị tác động: nút đi tới nếu mở được, chữ thường nếu không —
 * liên kết bấm vào ra "không có quyền" là liên kết nói dối. */
function nkDoiTuong(b, toiDa = 3) {
  const ds = (b.lien_ket || []).slice(0, toiDa);
  if (!ds.length) {
    const ct = b.chi_tiet || {};
    let ten = (b.tai_khoan && b.tai_khoan.ten) || b.doi_tuong || "";
    if ((!ten || NK_UUID_RE.test(ten)) && typeof ct === "object") {
      const duPhong = ct.tieu_de || ct.ma_don || ct.display_name || ct.ten || "";
      if (duPhong && !NK_UUID_RE.test(String(duPhong))) ten = String(duPhong);
      else if (ten && NK_UUID_RE.test(ten)) ten = `#${ten.slice(0, 8)}`;
    }
    return ten ? `<span class="nk-dt">${esc(ten)}</span>` : "";
  }
  return ds.map((lk) => lk.mo_duoc
    ? `<button type="button" class="nk-dt nk-dt--mo" data-nk-lk="${esc(lk.loai)}|${esc(lk.id)}"
        title="Mở ${esc((NK_LOAI_LK[lk.loai] || "").toLowerCase())}">${esc(lk.nhan)}</button>`
    : `<span class="nk-dt" title="${esc(NK_LOAI_LK[lk.loai] || "")} — không mở được với quyền hiện tại">${esc(lk.nhan)}</span>`).join("");
}

function nkKhoangGio(g) { return g ? `${g.so_lan} lần · ${nkGio(g.tu)} – ${nkGio(g.den)}` : ""; }

/* Danh sách chip điều kiện lọc đang áp dụng trong Popover Bộ lọc. */
function nkDanhSachChipLoc() {
  const dm = nk.danhMuc || {};
  const l = nk.loc || {};
  const tim = (ds, ma) => {
    const x = (ds || []).find((i) => String(i.ma ?? i.id) === String(ma));
    return x ? (x.nhan ?? x.ten) : ma;
  };
  const cauHinh = [
    ["loai_doi_tuong", "Đối tượng", (v) => tim(NK_LOAI_DOI_TUONG, v)],
    ["nhom", "Loại hành động", (v) => tim(dm.nhom, v)],
    ["loai_tac_nhan", "Tác nhân", (v) => tim(dm.loai_tac_nhan, v)],
    ["nguoi_id", "Người thực hiện", (v) => tim(dm.nguoi, v)],
    ["trang_thai", "Trạng thái", (v) => tim(dm.trang_thai, v)],
    ["tu", "Từ", nkGio],
    ["den", "Đến", nkGio],
    ["hoi_thoai_id", "Hội thoại", nkNgan],
    ["luot_id", "Lượt AI", nkNgan],
    ["kind", "Chỉ sự kiện", (v) => l.kind_nhan || v],
  ];
  const chips = cauHinh.filter(([k]) => Boolean(l[k])).map(([k, ten, fmt]) => ({ k, nhan: `${ten}: ${fmt(l[k])}` }));
  if (!nk.gom) chips.push({ k: "gom", nhan: "Tắt gộp sự kiện lặp" });
  return chips;
}

function nkVeKhung(el) {
  const dm = nk.danhMuc || { nhom: [], loai_tac_nhan: [], trang_thai: [], nguoi: [] };
  const chon = (name, nhan, ds, giaTri) => `<label class="field"><span>${nhan}</span>
    <select name="${name}"><option value="">Tất cả</option>${(ds || []).map((x) =>
    `<option value="${esc(x.ma ?? x.id)}"${String(giaTri || "") === String(x.ma ?? x.id) ? " selected" : ""}>${esc(x.nhan ?? x.ten)}</option>`).join("")}</select></label>`;
  const suKien = nk.xem === "su_kien";
  const chips = nkDanhSachChipLoc();
  const soLoc = chips.length;
  const chipHtml = suKien && soLoc
    ? `<div class="nk-chips" data-nk-chips aria-label="Điều kiện lọc đang áp dụng">
        ${chips.map((c) => `<span class="nhan-loc__chip"><span>${esc(c.nhan)}</span>
          <button type="button" class="btn btn--sm btn--ghost nhan-loc__bo" data-nk-bo-chip="${esc(c.k)}" aria-label="Bỏ lọc ${esc(c.nhan)}">✕</button></span>`).join("")}
        <button type="button" class="btn btn--sm btn--ghost" data-nk-xoa-loc>Xóa lọc</button>
      </div>` : "";
  el.innerHTML = `<section class="panel nk-khung">
      <h2 class="panel__head nk-head">Nhật ký hoạt động</h2>
      <div class="tabs nk-tabs" role="tablist">
        <button type="button" class="tabbar__nut" role="tab" data-nk-xem="su_kien" aria-selected="${suKien}">Sự kiện</button>
        <button type="button" class="tabbar__nut" role="tab" data-nk-xem="de_xuat" aria-selected="${!suKien}">Đề xuất của AI &amp; phê duyệt</button>
      </div>
      <div class="nk-hien" ${suKien ? "" : "hidden"}>
        <!-- KHÔNG dùng lớp .modeswitch__opt: applyRuntime() (01-nen.js) khoá lớp ấy khi AI tắt. -->
        <div class="nk-hien__nhom" role="group" aria-label="Phân loại nhật ký">
          ${NK_HIEN.map((x) => `<button type="button" class="nk-hien__opt${nk.hien === x.ma ? " is-on" : ""}"
            data-nk-hien="${x.ma}" aria-pressed="${nk.hien === x.ma}">${esc(x.nhan)}</button>`).join("")}
        </div>
      </div>
      <div class="nk-toolbar" ${suKien ? "" : "hidden"}>
        <div class="nk-search-wrap">
          <input type="search" class="nk-search" data-nk-q name="q_nhanh" maxlength="120"
            value="${esc(nk.loc.q || "")}" placeholder="Tìm kiếm hành động, đối tượng…"
            aria-label="Tìm kiếm hành động, đối tượng">
        </div>
        <div class="nk-loc-wrap">
          <button type="button" class="btn nk-btn-tool nhan-loc__nut${soLoc > 0 || nk.moLoc ? " is-on" : ""}"
            data-nk-mo-loc aria-expanded="${nk.moLoc ? "true" : "false"}" aria-controls="nkLocPop">
            ${NK_ICON_LOC}<span>Bộ lọc</span>
            <span class="nhan-loc__dem" data-nk-dem-loc${soLoc > 0 ? "" : " hidden"}>${soLoc}</span>
          </button>
          <form class="nhan-loc__khung nk-loc-pop" id="nkLocPop" data-nk-loc role="dialog" aria-label="Bộ lọc nhật ký" ${nk.moLoc ? "" : "hidden"}>
            <div class="nk-loc-grid">
              ${chon("loai_doi_tuong", "Loại đối tượng", NK_LOAI_DOI_TUONG, nk.loc.loai_doi_tuong)}
              ${chon("nhom", "Loại hành động", dm.nhom, nk.loc.nhom)}
              ${chon("loai_tac_nhan", "Tác nhân", dm.loai_tac_nhan, nk.loc.loai_tac_nhan)}
              ${chon("nguoi_id", "Người thực hiện", dm.nguoi, nk.loc.nguoi_id)}
              <label class="field"><span>Từ thời gian</span><input type="datetime-local" name="tu" value="${esc(nk.loc.tu_o || "")}"></label>
              <label class="field"><span>Đến thời gian</span><input type="datetime-local" name="den" value="${esc(nk.loc.den_o || "")}"></label>
              <label class="field"><span>Mã hội thoại</span><input type="text" name="hoi_thoai_id" value="${esc(nk.loc.hoi_thoai_id || "")}" placeholder="Dán mã hội thoại" autocomplete="off"></label>
              <label class="field"><span>Mã lượt AI</span><input type="text" name="luot_id" value="${esc(nk.loc.luot_id || "")}" placeholder="Dán mã lượt AI" autocomplete="off"></label>
              ${chon("trang_thai", "Trạng thái", dm.trang_thai, nk.loc.trang_thai)}
              <label class="nhan-loc__muc nk-loc-gom">
                <input type="checkbox" name="gom" data-nk-gom${nk.gom ? " checked" : ""}>
                <span>Gộp sự kiện lặp liên tiếp</span>
              </label>
            </div>
            <div class="nhan-loc__chan">
              <button type="button" class="btn btn--sm btn--ghost" data-nk-xoa-loc>Xóa lọc</button>
              <button type="submit" class="btn btn--sm btn--primary" data-nk-ap-dung>Áp dụng</button>
            </div>
          </form>
        </div>
        <button type="button" class="btn nk-btn-tool" data-nk-csv>${NK_ICON_CSV}<span>Xuất CSV</span></button>
      </div>
      ${chipHtml}
      <div data-nk-ds><p class="empty">Đang tải…</p></div>
      <div class="ls-trang nk-footer" data-nk-trang></div>
    </section>
    <div class="nk-backdrop" data-nk-backdrop data-nk-dong-ct hidden></div>
    <aside class="cvx-ngan nk-ngan" data-nk-chi-tiet aria-label="Chi tiết sự kiện" hidden></aside>`;
}

/* Một hàng bảng dữ liệu 5 cột: Thời gian | Người thực hiện | Hành động | Đối tượng | Kết quả. */
function nkDong(b) {
  const nhomPhu = nkNhanMuc((b.muc_do || {}).ma, (b.muc_do || {}).nhan);
  const g = b.gom;
  const dt = nkDoiTuong(b);
  const kqText = nkKetQuaHienThi(b, b.ket_qua);
  const kqTone = nkKetQuaTone(b, kqText);
  return `<tr class="nk-tr${nk.moId === b.id ? " is-mo" : ""}" data-nk-dong="${b.id}">
    <td class="nk-td nk-td--time">${esc(nkGio(b.luc))}</td>
    <td class="nk-td nk-td--actor" title="${esc(nkTacNhan(b))}">${esc(nkTacNhan(b, true))}</td>
    <td class="nk-td nk-td--action">
      <div class="nk-act-main">
        <button type="button" class="nk-act-btn" data-nk-mo="${b.id}">${esc(b.hanh_dong)}</button>
        ${g ? `<span class="nk-dem" title="${esc(nkKhoangGio(g))}">×${esc(g.so_lan)}</span>` : ""}
      </div>
      <div class="nk-act-sub">${esc(nhomPhu)}${g ? ` · ${esc(nkKhoangGio(g))} · <button type="button" class="nk-tung" data-nk-tung="${esc(b.kind)}" data-nk-tung-nhan="${esc(b.hanh_dong)}">Xem từng lần</button>` : ""}</div>
    </td>
    <td class="nk-td nk-td--target">${dt || '<span class="nk-muted">Chưa xác định</span>'}</td>
    <td class="nk-td nk-td--result"><span class="nk-kq nk-kq--${kqTone}">${esc(kqText)}</span></td>
  </tr>`;
}

function nkVeBangSuKien(items) {
  if (!items || !items.length) return '<p class="empty">Không có sự kiện nào khớp bộ lọc.</p>';
  return `<div class="bang-cuon"><table class="nk-table">
    <thead>
      <tr><th scope="col">Thời gian</th><th scope="col">Người thực hiện</th><th scope="col">Hành động</th><th scope="col">Đối tượng</th><th scope="col">Kết quả</th></tr>
    </thead>
    <tbody>${items.map(nkDong).join("")}</tbody>
  </table></div>`;
}

async function nkTai(imLang = false) {
  const el = nk.el;
  if (!el) return;
  const seq = ++nk.reqSeq;
  const ds = el.querySelector("[data-nk-ds]");
  const trang = el.querySelector("[data-nk-trang]");
  if (!ds || !trang) return;
  ds.setAttribute("aria-busy", "true");
  if (!imLang) ds.innerHTML = '<p class="empty">Đang tải…</p>';
  try {
    const truoc = nk.conTro[nk.conTro.length - 1];
    const kq = nk.xem === "de_xuat"
      ? await api("/nhat-ky/de-xuat?" + new URLSearchParams(truoc ? { truoc } : {}).toString())
      : await api("/nhat-ky?" + nkChuoiLoc(truoc ? { truoc } : {}));
    if (seq !== nk.reqSeq) return;
    ds.innerHTML = nk.xem === "de_xuat"
      ? (kq.items.length ? `<div class="rows">${kq.items.map(nkDongDeXuat).join("")}</div>` : '<p class="empty">Chưa có đề xuất nào của AI.</p>')
      : nkVeBangSuKien(kq.items);
    nk.trangNay = kq;
    const so = (kq.items || []).length;
    const nhanDem = nk.xem === "de_xuat" ? `${so} đề xuất` : `${so} sự kiện`;
    trang.innerHTML = (!so && !nk.conTro.length) ? "" : `<span class="nk-footer__meta">${esc(nhanDem)}${nk.conTro.length ? ` · Trang ${nk.conTro.length + 1}` : ""}</span>
      <nav class="nk-pager" aria-label="Phân trang nhật ký">
        <button type="button" class="btn btn--sm btn--ghost nk-pager__btn" data-nk-truoc ${nk.conTro.length ? "" : "disabled"} aria-label="Trang trước" title="Mới hơn">‹</button>
        <span class="nk-pager__num">${nk.conTro.length + 1}</span>
        <button type="button" class="btn btn--sm btn--ghost nk-pager__btn" data-nk-sau ${kq.next_cursor ? "" : "disabled"} aria-label="Trang sau" title="Cũ hơn">›</button>
      </nav>`;
  } catch (e) {
    if (seq !== nk.reqSeq) return;
    ds.innerHTML = `<div class="nk-error"><p class="empty" role="alert">Không tải được nhật ký: ${esc(e.message)}</p>
      <button type="button" class="btn btn--sm btn--ghost" data-nk-thu-lai>Thử lại</button></div>`;
    trang.innerHTML = "";
  } finally {
    if (seq === nk.reqSeq) ds.setAttribute("aria-busy", "false");
  }
}

/* Tab "Đề xuất của AI & phê duyệt" — giữ nguyên hành vi và cấu trúc hiện có. */
function nkDongDeXuat(d) {
  const tt = d.trang_thai || {};
  const tone = (tt.ma === "cho_duyet" || tt.ma === "cho_xu_ly_thu_cong" || tt.ma === "dang_thuc_thi")
    ? "assist"
    : (tt.ma === "tu_choi" || tt.ma === "loi") ? "halt" : "auto";
  const quyet = d.nguoi_quyet
    ? `${tt.ma === "da_xu_ly_thu_cong" ? "xử lý thủ công" : "duyệt"} bởi ${d.nguoi_quyet}${d.luc_quyet ? " lúc " + nkGioNgan(d.luc_quyet) : ""}`
    : "";
  const sua = d.nguoi_sua ? `sửa bởi ${d.nguoi_sua}` : "";
  return `<div class="row">
    <span class="row__flag row__flag--${tone}"></span>
    <span class="row__body">
      <span class="row__title">${esc((d.de_xuat_boi || {}).ten || "AI")} đề xuất trả lời
        <span class="tag tag--${tone === "auto" ? "plain" : tone}">${esc(tt.nhan || "")}</span></span>
      <span class="row__sub">${esc(d.tom_tat || "")}</span>
      <span class="row__sub">${esc([sua, quyet].filter(Boolean).join(" · ") || "chưa ai quyết")}</span>
    </span>
    <span class="row__side">
      ${d.luot_id && nkCo("nhat_ky.doc") ? `<button type="button" class="row__nut" data-nk-mo-luot="${esc(d.luot_id)}">Xem lượt AI</button>` : ""}
      <span class="row__time">${esc(nkGioNgan(d.luc_de_xuat))}</span>
    </span>
  </div>`;
}

function nkCT(tieu, chi) {
  return typeof dongCT === "function" ? dongCT(esc(tieu), chi)
    : `<div class="ctt__dong"><b>${esc(tieu)}</b><span>${chi}</span></div>`;
}

function nkKhungNgan(tieuPhu, thanHtml, tieuDe = "") {
  return `<header class="cvx-ngan__dau">
    <div class="cvx-ngan__hang"><span class="hint">${esc(tieuPhu)}</span>
      <button type="button" class="btn btn--sm btn--ghost cvx-ngan__dong" data-nk-dong-ct aria-label="Đóng chi tiết">✕</button></div>
    ${tieuDe ? `<h3 class="cvx-ngan__ten" id="nkDetailTitle" tabindex="-1">${esc(tieuDe)}</h3>` : ""}
  </header><div class="cvx-ngan__than">${thanHtml}</div>`;
}

/* Một lượt AI theo thứ tự: tin khách → các bước → câu trả lời (kèm căn cứ). */
function nkVeLuot(l) {
  if (!l) return "";
  const buoc = (l.buoc || []).map((b) => `<div class="lichsu__dong">
      <b>${esc(b.hanh_dong)}</b>
      <span class="msg__meta">${esc(nkGio(b.luc))} · ${esc((b.trang_thai || {}).nhan || "")}${b.ket_qua ? " · " + esc(nkVietHoaChuoi(b.ket_qua)) : ""}</span></div>`).join("");
  const traLoi = (l.tra_loi || []).map((t) => {
    const dv = t.dau_vet || {};
    const tl = (dv.tri_thuc || []).map((x) => `<li><b>${esc(x.title || "(không tên)")}</b>${x.version != null ? ` <span class="tag tag--plain">phiên bản ${esc(x.version)}</span>` : ""}${x.trich ? `<blockquote class="ctt__trich">${esc(x.trich)}</blockquote>` : ""}</li>`).join("");
    const cc = (dv.cong_cu || []).map((c) => `<li><b>${esc(c.ten)}</b><pre class="pre">${esc(JSON.stringify(c.ket_qua ?? null, null, 2))}</pre></li>`).join("");
    return `<div class="lichsu__dong">
      <b>Câu trả lời · ${esc(nkVietHoaDon(t.trang_thai || ""))}</b>
      <span class="msg__meta">${esc(nkGio(t.luc))}${t.sua_boi ? " · sửa bởi " + esc(t.sua_boi) : ""}${t.duyet_boi ? " · duyệt bởi " + esc(t.duyet_boi) : ""}</span>
      <p>${esc(t.noi_dung || "")}</p>
      ${dv.luoi ? nkCT("Lớp lưới đã bắt", esc(dv.luoi.nhan || dv.luoi.ma || "")) : ""}
      ${dv.chuyen_nguoi && dv.chuyen_nguoi.co ? nkCT("Chuyển người", esc(dv.chuyen_nguoi.ly_do || "")) : ""}
      <h4 class="ctt__dau">Tài liệu đã dùng (ảnh chụp lúc xử lý)</h4>
      ${tl ? `<ul class="ctt__ds">${tl}</ul>` : '<p class="hint">Không trích tài liệu nào.</p>'}
      <h4 class="ctt__dau">Dữ liệu công cụ trả về (ảnh chụp lúc xử lý)</h4>
      ${cc ? `<ul class="ctt__ds">${cc}</ul>` : '<p class="hint">Không gọi công cụ nào.</p>'}
    </div>`;
  }).join("");
  return `<section class="lichsu" aria-label="Lượt AI">
    <h4 class="ctt__dau">Lượt AI ${esc(nkNgan(l.luot_id))}</h4>
    ${l.tin_khach ? `<div class="lichsu__dong"><b>Tin khách</b><span class="msg__meta">${esc(nkGio(l.tin_khach.luc))}</span>
      <p>${esc(l.tin_khach.noi_dung || "(không đọc được nội dung)")}</p></div>` : ""}
    ${buoc || '<p class="hint">Lượt này không để lại dòng nhật ký nào.</p>'}${traLoi}
  </section>`;
}

function nkVeChiTiet(b) {
  const tt = b.trang_thai || {};
  const ghi = nkCo("nhat_ky.su_co");
  const laSuCo = b.kind === "su_co.danh_dau";
  const nut = [
    ghi && !b.kind.startsWith("su_co.") && b.kind !== "nhat_ky.giai_trinh" && tt.ma !== "su_co"
      ? `<button type="button" class="btn btn--sm btn--halt" data-nk-su-co="${b.id}">Đánh dấu sự cố</button>` : "",
    ghi && laSuCo ? `<button type="button" class="btn btn--sm" data-nk-buoc="${b.id}">Thêm bước can thiệp</button>
      <button type="button" class="btn btn--sm" data-nk-ket-thuc="${b.id}">Kết thúc sự cố</button>` : "",
    ghi ? `<button type="button" class="btn btn--sm btn--ghost" data-nk-giai-trinh="${b.id}">Giải trình / đính chính</button>` : "",
    b.su_kien_goc ? `<button type="button" class="btn btn--sm btn--ghost" data-nk-mo="${b.su_kien_goc}">Mở dòng gốc #${esc(b.su_kien_goc)}</button>` : "",
    b.hoi_thoai_id ? `<button type="button" class="btn btn--sm btn--ghost" data-nk-loc-ht="${esc(b.hoi_thoai_id)}">Lọc theo hội thoại</button>` : "",
    `<button type="button" class="btn btn--sm btn--ghost" data-nk-dong-ct>Đóng</button>`,
  ].filter(Boolean).join("");
  const lien = (b.lien_quan || []).map((x) => `<div class="lichsu__dong">
      <b>${esc(x.hanh_dong)}</b>
      <span class="msg__meta">${esc(nkGio(x.luc))} · ${esc(nkTacNhan(x))}</span>
      ${x.chi_tiet && x.chi_tiet.ghi_chu ? `<p>${esc(x.chi_tiet.ghi_chu)}</p>` : ""}
      ${x.chi_tiet && x.chi_tiet.ket_qua ? `<p><b>Kết quả:</b> ${esc(nkVietHoaChuoi(x.chi_tiet.ket_qua))}</p>` : ""}
      ${x.chi_tiet && x.chi_tiet.nhan ? `<p>${esc(x.chi_tiet.nhan)}</p>` : ""}
    </div>`).join("");
  const che = { auto: "AI tự trả lời", assist: "AI soạn nháp chờ duyệt" }[b.che_do_ai] || b.che_do_ai;
  const uq = { khong_su_dung: "Không sử dụng", co_phe_duyet: "Có phê duyệt", tu_dong: "Tự động" }[b.muc_uy_quyen] || b.muc_uy_quyen;
  const nhomNhan = [nkNhanMuc((b.muc_do || {}).ma, (b.muc_do || {}).nhan), (b.nhom || {}).nhan].filter(Boolean).join(" · ");
  const than = `<div class="ctt">
      ${nkCT("Thời gian", esc(nkGio(b.luc)))}
      ${nkCT("Người thực hiện", esc(nkTacNhan(b)))}
      ${nkCT("Hành động", esc(b.hanh_dong))}
      ${nkCT("Tài khoản / đối tượng", nkDoiTuong(b, 6) || "Chưa xác định")}
      ${nkCT("Trạng thái", esc(tt.nhan || "—"))}
      ${nkCT("Kết quả", esc(nkKetQuaHienThi(b, b.ket_qua)))}
      ${b.gom ? nkCT("Lặp lại", esc(nkKhoangGio(b.gom))) : ""}
      ${b.che_do_ai ? nkCT("Chế độ AI", esc(che)) : ""}
      ${b.muc_uy_quyen ? nkCT("Mức uỷ quyền", esc(uq)) : ""}
      <details class="ctt__kt"><summary>Dữ liệu kỹ thuật (đã che thông tin nhạy cảm)</summary>
        ${nkCT("Mã sự kiện", `<span class="mono">#${esc(b.id)} · ${esc(b.kind)}</span>`)}
        ${b.hoi_thoai_id ? nkCT("Mã hội thoại", `<span class="mono">${esc(b.hoi_thoai_id)}</span>`) : ""}
        ${b.luot_id ? nkCT("Mã lượt AI", `<span class="mono">${esc(b.luot_id)}</span>`) : ""}
        <pre class="pre">${esc(JSON.stringify(b.chi_tiet || {}, null, 2))}</pre></details>
      ${lien ? `<h4 class="ctt__dau">Sự cố &amp; giải trình</h4><section class="lichsu">${lien}</section>` : ""}
      ${b.luot ? nkVeLuot(b.luot) : ""}
    </div><div class="rowbtns nk-ct-actions">${nut}</div>`;
  return nkKhungNgan(`${nhomNhan} · Chỉ đọc`, than, b.hanh_dong);
}

function nkMoKhungChiTiet() {
  const khung = nk.el && nk.el.querySelector("[data-nk-chi-tiet]");
  const nen = nk.el && nk.el.querySelector("[data-nk-backdrop]");
  if (!khung) return null;
  if (khung.hidden) nk.quayVe = document.activeElement;
  khung.hidden = false;
  if (nen) nen.hidden = false;
  document.body?.classList.add("cvx-khoa-cuon");
  return khung;
}

function nkDongChiTiet() {
  nk.moId = null;
  const khung = nk.el && nk.el.querySelector("[data-nk-chi-tiet]");
  const nen = nk.el && nk.el.querySelector("[data-nk-backdrop]");
  if (khung) { khung.hidden = true; khung.innerHTML = ""; }
  if (nen) nen.hidden = true;
  nk.el?.querySelectorAll("[data-nk-dong].is-mo").forEach((r) => r.classList.remove("is-mo"));
  document.body?.classList.remove("cvx-khoa-cuon");
  const ve = nk.quayVe;
  nk.quayVe = null;
  if (ve && document.contains(ve)) ve.focus({ preventScroll: true });
}

async function nkMo(id) {
  const khung = nkMoKhungChiTiet();
  if (!khung) return;
  nk.moId = Number(id);
  nk.el?.querySelectorAll("[data-nk-dong]").forEach((r) => { r.classList.toggle("is-mo", Number(r.dataset.nkDong) === nk.moId); });
  khung.innerHTML = nkKhungNgan("Chi tiết sự kiện", '<p class="empty">Đang tải…</p>');
  try {
    khung.innerHTML = nkVeChiTiet(await api(`/nhat-ky/${id}`));
    khung.querySelector("#nkDetailTitle")?.focus({ preventScroll: true });
  } catch (e) {
    khung.innerHTML = nkKhungNgan("Chi tiết sự kiện", `<p class="empty" role="alert">Không tải được: ${esc(e.message)}</p>`);
  }
}

async function nkMoLuot(luotId) {
  const khung = nkMoKhungChiTiet();
  if (!khung) return;
  khung.innerHTML = nkKhungNgan("Chi tiết lượt AI", '<p class="empty">Đang tải…</p>');
  try {
    const html = nkVeLuot(await api(`/nhat-ky/luot/${encodeURIComponent(luotId)}`))
      + '<div class="rowbtns nk-ct-actions"><button type="button" class="btn btn--sm btn--ghost" data-nk-dong-ct>Đóng</button></div>';
    khung.innerHTML = nkKhungNgan("Chi tiết lượt AI · Chỉ đọc", html, `Lượt AI ${nkNgan(luotId)}`);
  } catch (e) {
    khung.innerHTML = nkKhungNgan("Chi tiết lượt AI", `<p class="empty" role="alert">Không tải được: ${esc(e.message)}</p>`);
  }
}

function nkDongPopLoc() {
  if (!nk.moLoc) return;
  nk.moLoc = false;
  const pop = nk.el && nk.el.querySelector("#nkLocPop");
  const nut = nk.el && nk.el.querySelector("[data-nk-mo-loc]");
  if (pop) pop.hidden = true;
  if (nut) {
    nut.setAttribute("aria-expanded", "false");
    nut.classList.toggle("is-on", nkDanhSachChipLoc().length > 0);
  }
}

async function nkApDungTim(rawVal) {
  const val = (rawVal || "").trim();
  if ((nk.loc.q || "") === val) return;
  nk.loc = { ...nk.loc, q: val };
  if (!val) delete nk.loc.q;
  nk.conTro = [];
  await nkTai();
}

/* Ghi một dòng mới (sự cố, bước, kết thúc, giải trình) rồi mở lại dòng gốc. */
async function nkGhi(duong, hop, moLai) {
  const d = await hoiHop(hop);
  if (!d) return;
  try {
    await api(duong, { method: "POST", body: JSON.stringify(d) });
    toast("Đã ghi vào nhật ký.");
    await nkTai();
    if (moLai) await nkMo(moLai);
  } catch (e) { toast(e.message, true); }
}

async function nkXuLyClick(e) {
  const tim = (sel) => e.target.closest(sel);
  let o;
  if ((o = tim("[data-nk-mo-loc]"))) {
    e.stopPropagation();
    nk.moLoc = !nk.moLoc;
    const pop = nk.el.querySelector("#nkLocPop");
    if (pop) pop.hidden = !nk.moLoc;
    o.setAttribute("aria-expanded", nk.moLoc ? "true" : "false");
    o.classList.toggle("is-on", nk.moLoc || nkDanhSachChipLoc().length > 0);
  } else if ((o = tim("[data-nk-lk]"))) {
    e.stopPropagation();
    const [loai, id] = o.dataset.nkLk.split("|");
    await nkDiToi({ loai, id });
  } else if ((o = tim("[data-nk-tung]"))) {
    e.stopPropagation();
    nk.loc = { ...nk.loc, kind: o.dataset.nkTung, kind_nhan: o.dataset.nkTungNhan };
    nk.hien = "tat_ca"; nk.gom = false; nk.moLoc = false; nk.conTro = [];
    nkVeKhung(nk.el); await nkTai();
  } else if ((o = tim("[data-nk-bo-chip]"))) {
    const k = o.dataset.nkBoChip;
    if (k === "gom") nk.gom = true;
    else if (k === "tu") { delete nk.loc.tu; delete nk.loc.tu_o; }
    else if (k === "den") { delete nk.loc.den; delete nk.loc.den_o; }
    else if (k === "kind") { delete nk.loc.kind; delete nk.loc.kind_nhan; }
    else delete nk.loc[k];
    nk.conTro = []; nk.moLoc = false;
    nkVeKhung(nk.el); await nkTai();
  } else if ((o = tim("[data-nk-hien]"))) {
    nk.hien = o.dataset.nkHien; nk.conTro = []; nk.moLoc = false;
    nkVeKhung(nk.el); await nkTai();
  } else if ((o = tim("[data-nk-xem]"))) {
    nk.xem = o.dataset.nkXem; nk.conTro = []; nk.moLoc = false; nkDongChiTiet();
    nkVeKhung(nk.el); await nkTai();
  } else if ((o = tim("[data-nk-loc-ht]"))) {
    e.stopPropagation();
    nk.loc = { ...nk.loc, hoi_thoai_id: o.dataset.nkLocHt };
    nk.conTro = []; nk.moLoc = false;
    nkVeKhung(nk.el); await nkTai();
  } else if ((o = tim("[data-nk-mo-luot]"))) {
    await nkMoLuot(o.dataset.nkMoLuot);
  } else if ((o = tim("[data-nk-mo]"))) {
    await nkMo(o.dataset.nkMo);
  } else if (tim("[data-nk-dong-ct]")) {
    nkDongChiTiet();
  } else if (tim("[data-nk-thu-lai]")) {
    await nkTai();
  } else if (tim("[data-nk-sau]")) {
    if (nk.trangNay && nk.trangNay.next_cursor) { nk.conTro.push(nk.trangNay.next_cursor); await nkTai(); }
  } else if (tim("[data-nk-truoc]")) {
    if (nk.conTro.length) { nk.conTro.pop(); await nkTai(); }
  } else if (tim("[data-nk-xoa-loc]")) {
    nk.loc = nk.loc.q ? { q: nk.loc.q } : {};
    nk.gom = true; nk.moLoc = false; nk.conTro = [];
    nkVeKhung(nk.el); await nkTai();
  } else if (tim("[data-nk-csv]")) {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(nk.loc)) {
      if (v && k !== "kind_nhan" && !k.endsWith("_o")) p.set(k, v);
    }
    if (nkMucDo()) p.set("muc_do", nkMucDo());
    window.open("/api/nhat-ky/xuat.csv?" + p.toString(), "_blank");
  } else if ((o = tim("[data-nk-su-co]"))) {
    await nkGhi(`/nhat-ky/${o.dataset.nkSuCo}/su-co`, {
      tieu_de: "Đánh dấu sự cố", nut: "Đánh dấu", nguy_hiem: true,
      phu: "Ghi thành một dòng MỚI trỏ về hành động này; dòng gốc giữ nguyên.",
      truong: [{ name: "ghi_chu", label: "Vì sao đây là sự cố", type: "textarea", required: true, maxlength: 2000 }],
    }, o.dataset.nkSuCo);
  } else if ((o = tim("[data-nk-buoc]"))) {
    const dm = (nk.danhMuc && nk.danhMuc.buoc_can_thiep) || [];
    await nkGhi(`/nhat-ky/su-co/${o.dataset.nkBuoc}/buoc`, {
      tieu_de: "Bước can thiệp", nut: "Ghi bước",
      truong: [
        { name: "loai", label: "Đã làm gì", type: "select", required: true, options: dm.map((x) => ({ value: x.ma, label: x.nhan })) },
        { name: "ghi_chu", label: "Ghi chú", type: "textarea", maxlength: 2000 },
      ],
    }, o.dataset.nkBuoc);
  } else if ((o = tim("[data-nk-ket-thuc]"))) {
    await nkGhi(`/nhat-ky/su-co/${o.dataset.nkKetThuc}/ket-thuc`, {
      tieu_de: "Kết thúc sự cố", nut: "Kết thúc",
      truong: [
        { name: "ket_qua", label: "Kết quả", required: true, maxlength: 500 },
        { name: "ghi_chu", label: "Ghi chú", type: "textarea", maxlength: 2000 },
      ],
    }, o.dataset.nkKetThuc);
  } else if ((o = tim("[data-nk-giai-trinh]"))) {
    await nkGhi(`/nhat-ky/${o.dataset.nkGiaiTrinh}/giai-trinh`, {
      tieu_de: "Giải trình / đính chính", nut: "Ghi",
      phu: "Nhật ký không sửa được. Lời giải trình là một dòng mới đi kèm dòng này.",
      truong: [{ name: "ghi_chu", label: "Nội dung", type: "textarea", required: true, maxlength: 2000 }],
    }, o.dataset.nkGiaiTrinh);
  }
}

function nkCapNhatDanhMuc(el) {
  const form = el.querySelector("[data-nk-loc]");
  const dm = nk.danhMuc;
  if (!form || !dm) return;
  for (const [name, ds] of [["loai_tac_nhan", dm.loai_tac_nhan], ["nguoi_id", dm.nguoi], ["nhom", dm.nhom], ["trang_thai", dm.trang_thai]]) {
    const sel = form.elements[name];
    if (!sel) continue;
    ganLuaChon(sel, '<option value="">Tất cả</option>' + (ds || []).map((x) =>
      `<option value="${esc(x.ma ?? x.id)}">${esc(x.nhan ?? x.ten)}</option>`).join(""));
  }
}

window.GAN_TAB = window.GAN_TAB || {};
GAN_TAB["ht-nhat-ky"] = async (el) => {
  nk.el = el;
  if (!nkCo("nhat_ky.doc")) {
    el.innerHTML = '<section class="panel"><p class="empty">Cần quyền "Xem nhật ký kiểm toán" để xem mục này.</p></section>';
    return;
  }
  nkVeKhung(el);
  el.addEventListener("click", (e) => { nkXuLyClick(e); });
  el.addEventListener("input", (e) => {
    if (!e.target.matches("[data-nk-q]")) return;
    clearTimeout(nk.timTimer);
    nk.timTimer = setTimeout(() => nkApDungTim(e.target.value), 300);
  });
  el.addEventListener("keydown", async (e) => {
    if (e.key === "Enter" && e.target.matches("[data-nk-q]")) {
      e.preventDefault(); clearTimeout(nk.timTimer); await nkApDungTim(e.target.value);
    }
  });
  el.addEventListener("submit", async (e) => {
    const f = e.target.closest("[data-nk-loc]");
    if (!f) return;
    e.preventDefault();
    const d = Object.fromEntries(new FormData(f).entries());
    const qHien = (el.querySelector("[data-nk-q]")?.value || nk.loc.q || "").trim();
    const kindCu = nk.loc.kind ? { kind: nk.loc.kind, kind_nhan: nk.loc.kind_nhan } : {};
    nk.gom = f.elements.gom ? Boolean(f.elements.gom.checked) : true;
    nk.loc = {
      ...kindCu, ...(qHien ? { q: qHien } : {}),
      loai_doi_tuong: d.loai_doi_tuong || "",
      tu: nkIso(d.tu), den: nkIso(d.den), tu_o: d.tu || "", den_o: d.den || "",
      loai_tac_nhan: d.loai_tac_nhan || "", nguoi_id: d.nguoi_id || "", nhom: d.nhom || "",
      trang_thai: d.trang_thai || "", hoi_thoai_id: (d.hoi_thoai_id || "").trim(),
      luot_id: (d.luot_id || "").trim(),
    };
    nk.moLoc = false; nk.conTro = [];
    nkVeKhung(el); await nkTai();
  });
  el.closest("[data-gan]")?.addEventListener("tab:hien", () => { if (!nk.conTro.length) nkTai(true); });
  try {
    nk.danhMuc = await api("/nhat-ky/danh-muc");
    nkCapNhatDanhMuc(el);
  } catch (e) { toast(e.message, true); }
  if (!nk.reqSeq) await nkTai();
};

/* Đóng popover bộ lọc khi bấm ra ngoài hoặc nhấn Escape. */
document.addEventListener("click", (e) => {
  if (!nk.moLoc || !nk.el) return;
  const wrap = nk.el.querySelector(".nk-loc-wrap");
  if (wrap && !wrap.contains(e.target)) nkDongPopLoc();
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !nk.el) return;
  if (nk.moLoc) { nkDongPopLoc(); nk.el.querySelector("[data-nk-mo-loc]")?.focus(); return; }
  const ct = nk.el.querySelector("[data-nk-chi-tiet]");
  if (ct && !ct.hidden) nkDongChiTiet();
});

async function nkLamMoi() {
  if (nk.el && !nk.conTro.length && !nk.moLoc && nkCo("nhat_ky.doc")) await nkTai(true);
}
window.nkLamMoi = nkLamMoi;

/* ---------------- Nhật ký của MỘT hội thoại ----------------
 * Trong panel "Chi tiết" của hội thoại. Chỉ cần `hoi_thoai.doc` và hội
 * thoại thuộc kênh của người xem (máy chủ chặn). Tải khi BẤM. */
function veNhatKyHoiThoai(c) {
  const id = String(c.id);
  const bo = (state.nkHT || {})[id];
  if (!bo) {
    return `<h4 class="ctt__dau">Nhật ký hội thoại</h4>
      <button type="button" class="btn btn--sm btn--ghost" data-nk-ht="${esc(id)}">Xem việc AI và nhân viên đã làm</button>`;
  }
  if (bo.dangTai) return '<h4 class="ctt__dau">Nhật ký hội thoại</h4><p class="hint">Đang tải…</p>';
  if (bo.loi) return `<h4 class="ctt__dau">Nhật ký hội thoại</h4><p class="hint">Không tải được: ${esc(bo.loi)}</p>`;
  const dong = bo.items.map((b) => `<div class="lichsu__dong">
      <b>${esc(b.hanh_dong)}</b>
      <span class="msg__meta">${esc(nkGio(b.luc))} · ${esc(nkTacNhan(b))} · ${esc((b.trang_thai || {}).nhan || "")}</span>
      ${b.ket_qua ? `<p>${esc(nkVietHoaChuoi(b.ket_qua))}</p>` : ""}
      ${b.luot_id && (b.kind === "ai.tu_gui" || b.kind === "ai.soan_nhap")
      ? `<button type="button" class="msg__goc-nut" data-nk-ht-luot="${esc(id)}|${esc(b.luot_id)}">${bo.luot && bo.luot.luot_id === b.luot_id ? "Ẩn lượt AI" : "Xem lượt AI"}</button>` : ""}
      ${bo.luot && bo.luot.luot_id === b.luot_id && (b.kind === "ai.tu_gui" || b.kind === "ai.soan_nhap") ? nkVeLuot(bo.luot) : ""}
    </div>`).join("");
  return `<h4 class="ctt__dau">Nhật ký hội thoại</h4>${dong || '<p class="hint">Chưa có sự kiện nào.</p>'}`;
}

document.addEventListener("click", async (e) => {
  const nut = e.target.closest("[data-nk-ht], [data-nk-ht-luot]");
  if (!nut) return;
  state.nkHT = state.nkHT || {};
  if (nut.dataset.nkHt) {
    const id = nut.dataset.nkHt;
    state.nkHT[id] = { dangTai: true };
    if (state.openConv === id && typeof loadThread === "function") loadThread(id);
    try {
      const r = await api(`/nhat-ky/hoi-thoai/${id}?limit=50`);
      state.nkHT[id] = { items: r.items || [] };
    } catch (err) {
      state.nkHT[id] = { loi: err.message };
    }
  } else {
    const [id, luot] = nut.dataset.nkHtLuot.split("|");
    const bo = state.nkHT[id];
    if (!bo) return;
    if (bo.luot && bo.luot.luot_id === luot) { bo.luot = null; }
    else {
      try { bo.luot = await api(`/nhat-ky/hoi-thoai/${id}/luot/${encodeURIComponent(luot)}`); }
      catch (err) { toast(err.message, true); }
    }
  }
  const id = nut.dataset.nkHt || nut.dataset.nkHtLuot.split("|")[0];
  if (state.openConv === id && typeof loadThread === "function") loadThread(id);
});
/* ---------------- Ủy quyền thực thi của AI (mục 17) ----------------
 *
 * Hai phần:
 *   1. Tab Cấu hình AI Agent → Chính sách & Ủy quyền (`GAN_TAB["ai-chinh-sach"]`):
 *      mức của từng hành động — Không sử dụng / Có phê duyệt / Tự động.
 *   2. THẺ ĐỀ XUẤT trong luồng hội thoại: AI đã chuẩn bị một hành động cụ
 *      thể và chờ người có thẩm quyền. Thẻ là NỘI BỘ — nằm giữa khung, viền
 *      riêng, không bao giờ trông như tin đã gửi khách. Không có ô sửa: ở
 *      giai đoạn này người duyệt chỉ Duyệt hoặc Từ chối (phiếu việc 17.10).
 *
 * Mọi chốt thật nằm ở máy chủ (agent/core/uy_quyen.py, agent/api/uy_quyen_ai.py).
 * Nút ẩn/hiện ở đây chỉ để không mời một 403 — máy chủ vẫn kiểm lại.
 */

const dxTien = (n) => Number(n || 0).toLocaleString("vi-VN") + "đ";

const DX_TAG = {
  cho_duyet: "assist", da_duyet: "assist", da_thuc_hien: "auto",
  dang_thuc_thi: "assist", cho_xu_ly_thu_cong: "assist",
  loi: "halt", tu_choi: "plain", het_han: "plain",
};

function dxCoQuyen(q) {
  return !!(state.toiQuyen && state.toiQuyen.has(q));
}

/* ---------- 1. Tab Ủy quyền ---------- */

const DX_NHAN_MUC = {
  khong_su_dung: "Không sử dụng",
  co_phe_duyet: "Có phê duyệt",
  tu_dong: "Tự động",
};

function dxTinhQuyenHieuLuc(h, mucCauHinh, aiBat, cheDo) {
  if (h.cong_cu_bat === false) {
    return {
      nhan: "Công cụ đang tắt — Không tự thực hiện",
      tone: "halt",
      flag: "halt",
      giaiThich: `Công cụ ${h.cong_cu || h.ma} đang bị vô hiệu hóa ở Kỹ năng & Công cụ.`,
    };
  }
  if (!aiBat) {
    return {
      nhan: "Tạm ngừng xử lý hội thoại mới",
      tone: "halt",
      flag: "halt",
      giaiThich: "AI xử lý hội thoại toàn hệ thống đang tắt (quyền đã lưu vẫn được giữ nguyên).",
    };
  }
  if (mucCauHinh === "khong_su_dung") {
    return {
      nhan: "Không tự thực hiện",
      tone: "plain",
      flag: "halt",
      giaiThich: h.ma === "huy_don"
        ? "Chỉ ghi nhận yêu cầu huỷ lên đơn rồi chuyển nhân viên."
        : "Chuyển nhân viên xử lý.",
    };
  }
  if (cheDo !== "auto") {
    return {
      nhan: "Chờ phê duyệt",
      tone: "assist",
      flag: "assist",
      giaiThich: mucCauHinh === "tu_dong"
        ? "Đang ở chế độ Tự hành Gợi ý nên hành động tạo đề xuất chờ nhân viên duyệt."
        : "Tạo đề xuất chờ nhân viên có thẩm quyền duyệt.",
    };
  }
  if (mucCauHinh === "co_phe_duyet") {
    return {
      nhan: "Chờ phê duyệt",
      tone: "assist",
      flag: "assist",
      giaiThich: "Tạo đề xuất chờ nhân viên có thẩm quyền duyệt.",
    };
  }
  return {
    nhan: "Tự động có điều kiện",
    tone: "auto",
    flag: "auto",
    giaiThich: h.ma === "tao_don"
      ? "Tự chốt đơn dưới hạn mức khi đủ điều kiện; từ hạn mức trở lên vẫn chờ duyệt."
      : "Tự huỷ đơn khi đủ điều kiện trạng thái đơn/vận đơn; còn ERP hoặc hoàn tiền sẽ chuyển nhân viên.",
  };
}

const DX_DIEU_KIEN_NGAN = {
  tao_don: "Lên đơn từ giá danh mục và tồn kho sống khi khách đã xác nhận. Ở mức Tự động, đơn từ hạn mức trở lên vẫn chờ duyệt.",
  huy_don: "Huỷ đơn và trả kho với đơn chưa giao; không tự huỷ bên hệ thống kho/hãng vận chuyển. Ở mức Không sử dụng chỉ ghi nhận yêu cầu rồi chuyển nhân viên.",
};

function dxTip(nhan, thanHtml) {
  return `<span class="sla-tip-boc">
    <button type="button" class="sla-goi-y" data-sla-tip aria-expanded="false" aria-label="${esc(nhan)}">?</button>
    <span class="sla-tip" role="tooltip">${thanHtml}</span>
  </span>`;
}

function dxHieuLucHtml(hl) {
  return `<b>Quyền hiệu lực:</b> ${esc(hl.nhan)} — ${esc(hl.giaiThich)}`;
}

function dxDongHanhDong(h, sua, aiBat, cheDo) {
  const o = `<select class="dx-chon" data-dx-muc="${esc(h.ma)}"${sua ? "" : " disabled"} aria-label="Quyền cấu hình cho ${esc(h.ten)}">${["khong_su_dung", "co_phe_duyet", "tu_dong"].map((m) => `<option value="${m}"${m === h.muc ? " selected" : ""}>${esc(DX_NHAN_MUC[m])}</option>`).join("")}
  </select>`;
  const hl = dxTinhQuyenHieuLuc(h, h.muc, aiBat, cheDo);
  const moTa = DX_DIEU_KIEN_NGAN[h.ma] || [h.mo_ta, h.ghi_chu].filter(Boolean).join(" ");
  const macDinh = DX_NHAN_MUC[h.mac_dinh] || h.mac_dinh;
  const boSung = [
    `Mặc định: ${macDinh}.`,
    h.quyen_thi_hanh ? "Người duyệt cần có quyền xử lý đơn hàng." : "",
    h.sua_boi ? `Cập nhật gần nhất bởi ${h.sua_boi}.` : "",
  ].filter(Boolean).join(" ");
  const tipNghiepVu = dxTip(
    `Giải thích ${h.ten}`,
    `<span class="sla-tip__y" data-dx-hieu-luc="${esc(h.ma)}">${dxHieuLucHtml(hl)}</span>`
    + (moTa ? `<span class="sla-tip__y">${esc(moTa)}</span>` : "")
    + `<span class="sla-tip__y">${esc(boSung)}</span>`
  );
  const hanMuc = h.co_nguong
    ? `<div class="dx-hang dx-hang--phu">
        <div class="dx-nhan-hang">
          <span class="dx-ten-phu">Hạn mức tự động tạo đơn</span>
          ${dxTip(
            "Giải thích Hạn mức tự động tạo đơn",
            `<span class="sla-tip__y">Áp dụng khi Tạo đơn hàng ở mức Tự động và Chế độ tự hành là Tự động. Đơn từ hạn mức này trở lên chuyển sang Chờ duyệt.</span>`
            + `<span class="sla-tip__y">Mặc định hệ thống: ${esc(dxTien(h.nguong_mac_dinh))}.</span>`
          )}
        </div>
        <div class="dx-o-nhap">
          <input type="number" min="0" step="1000" aria-label="Hạn mức tự động tạo đơn (đ)" data-dx-nguong="${esc(h.ma)}" value="${esc(h.nguong_vnd ?? "")}"${sua ? "" : " disabled"}>
          <span class="dx-don-vi">đ</span>
        </div>
      </div>`
    : "";
  return `<div class="dx-muc" data-dx-dong="${esc(h.ma)}">
    <div class="dx-hang">
      <div class="dx-nhan-hang">
        <b class="dx-ten">${esc(h.ten)}</b>
        ${tipNghiepVu}
      </div>
      <div class="dx-dieu-khien">${o}</div>
    </div>
    ${hanMuc}
  </div>`;
}

async function ganChinhSachUyQuyen(goc) {
  if (!goc) return;
  const sua = dxCoQuyen("agent.dieu_khien");
  let duLieuHien = null;

  const datLoiForm = (msg) => {
    const kq = $("[data-dx-kq]", goc);
    if (!kq) return;
    kq.textContent = msg || "";
    kq.hidden = !msg;
  };

  const capNhatHieuLuc = () => {
    if (!duLieuHien) return;
    const aiBat = state.runtime ? state.runtime.enabled !== false : duLieuHien.ai_bat !== false;
    const cheDo = (state.runtime && state.runtime.mode) || duLieuHien.che_do_chung || "assist";
    const ds = (duLieuHien.hanh_dong || []).filter((h) => h.ho_tro && h.cau_hinh_duoc);
    ds.forEach((h) => {
      const dong = goc.querySelector(`[data-dx-dong="${CSS.escape(h.ma)}"]`);
      if (!dong) return;
      const sel = dong.querySelector(`[data-dx-muc="${CSS.escape(h.ma)}"]`);
      const muc = sel ? sel.value : h.muc;
      const hl = dxTinhQuyenHieuLuc(h, muc, aiBat, cheDo);
      const khoiHl = dong.querySelector(`[data-dx-hieu-luc="${CSS.escape(h.ma)}"]`);
      if (khoiHl) khoiHl.innerHTML = dxHieuLucHtml(hl);
    });
  };
  window.capNhatQuyenHieuLuc = capNhatHieuLuc;

  const ve = (d) => {
    duLieuHien = d;
    if (typeof applyRuntime === "function" && (d.ai_bat !== undefined || d.che_do_chung)) {
      applyRuntime({
        ...(state.runtime || {}),
        enabled: d.ai_bat !== undefined ? !!d.ai_bat : (state.runtime ? state.runtime.enabled : true),
        mode: d.che_do_chung || (state.runtime && state.runtime.mode) || "assist",
      });
    }
    const aiBat = state.runtime ? state.runtime.enabled !== false : d.ai_bat !== false;
    const cheDo = (state.runtime && state.runtime.mode) || d.che_do_chung || "assist";
    const coTheCauHinh = (d.hanh_dong || []).filter((h) => h.ho_tro && h.cau_hinh_duoc);
    const tipNhom = dxTip(
      "Giải thích phạm vi Quyền thực thi nghiệp vụ",
      `<span class="sla-tip__y">Cấu hình tại đây áp dụng chung toàn hệ thống và có thể bị giới hạn thêm theo tài khoản kênh, trạng thái hội thoại hoặc công tắc công cụ.</span>`
      + `<span class="sla-tip__y">Các hành động ngoài phạm vi ủy quyền và chuyển nhân viên khi chạm ranh giới an toàn luôn tuân theo quy tắc bắt buộc.</span>`
    );
    const tipHan = dxTip(
      "Giải thích Thời hạn đề xuất nghiệp vụ",
      `<span class="sla-tip__y">Thời gian đề xuất của AI còn hiệu lực để nhân viên phê duyệt.</span>`
      + `<span class="sla-tip__y">Mặc định: 24 giờ. Phạm vi cho phép: 1–${esc(d.han_toi_da_gio)} giờ.</span>`
    );
    goc.innerHTML = `<section class="panel dx-chinh-sach dx-khung">
      <h2 class="panel__head"><span>Quyền thực thi nghiệp vụ</span>${tipNhom}</h2>
      <div class="dx-ds">
        ${coTheCauHinh.map((h) => dxDongHanhDong(h, sua, aiBat, cheDo)).join("")}
        <div class="dx-muc">
          <div class="dx-hang">
            <div class="dx-nhan-hang">
              <span class="dx-ten">Thời hạn đề xuất nghiệp vụ</span>
              ${tipHan}
            </div>
            <div class="dx-o-nhap">
              <input type="number" min="1" max="${esc(d.han_toi_da_gio)}" step="1" required aria-label="Thời hạn đề xuất nghiệp vụ (giờ)" data-dx-han value="${esc(d.han_gio)}"${sua ? "" : " disabled"}>
              <span class="dx-don-vi">giờ</span>
            </div>
          </div>
        </div>
      </div>
      <div class="dx-cuoi">
        <span class="dx-loi" data-dx-kq aria-live="polite" hidden></span>
        ${sua ? '<button type="button" class="btn btn--sm btn--go" data-dx-luu>Lưu cấu hình ủy quyền</button>'
        : '<span class="row__sub">Bạn chỉ có quyền xem cấu hình này.</span>'}
      </div>
    </section>`;
  };
  /* Lần đầu tab hiện, khe vừa gắn mô-đun vừa phát `tab:hien` — gộp hai lời
   * gọi đang bay làm một, không tải hai lần. */
  let dangNap = null;
  let luotLuu = 0;
  const nap = () => dangNap || (dangNap = (async () => {
    const mocLuu = luotLuu;
    try {
      const d = await api("/ai-uy-quyen");
      if (mocLuu === luotLuu) ve(d);
    } catch (e) {
      if (mocLuu === luotLuu) {
        duLieuHien = null;
        goc.innerHTML = `<p class="empty">Không tải được cấu hình ủy quyền: ${esc(e.message)}</p>`;
      }
    }
  })().finally(() => { dangNap = null; }));
  goc.addEventListener("change", (e) => {
    if (e.target.closest("[data-dx-muc]")) capNhatHieuLuc();
  });
  goc.addEventListener("click", async (e) => {
    const nutLuu = e.target.closest("[data-dx-luu]");
    if (!nutLuu || nutLuu.disabled) return;
    datLoiForm("");
    const han = $("[data-dx-han]", goc);
    const maxHan = Number(han?.getAttribute("max") || 168);
    const hanVal = han ? han.value.trim() : "";
    const hanGio = Number(hanVal);
    if (!hanVal || !Number.isInteger(hanGio) || hanGio < 1 || hanGio > maxHan) {
      const msg = `Thời hạn đề xuất phải là số nguyên từ 1 tới ${maxHan} giờ.`;
      datLoiForm(msg);
      toast(msg, true);
      return;
    }
    const hanh_dong = {};
    $$("[data-dx-muc]", goc).forEach((s) => { hanh_dong[s.dataset.dxMuc] = { muc: s.value }; });
    for (const o of $$("[data-dx-nguong]", goc)) {
      const ma = o.dataset.dxNguong;
      const v = o.value.trim();
      if (v !== "") {
        const so = Number(v);
        if (!Number.isFinite(so) || so < 0) {
          const msg = "Hạn mức tự động tạo đơn không được âm.";
          datLoiForm(msg);
          toast(msg, true);
          return;
        }
        if (hanh_dong[ma]) hanh_dong[ma].nguong_vnd = Math.trunc(so);
      }
    }
    luotLuu += 1;
    nutLuu.disabled = true;
    try {
      ve(await api("/ai-uy-quyen", {
        method: "PUT",
        body: JSON.stringify({ hanh_dong, han_gio: hanGio }),
      }));
      toast("Đã lưu cấu hình ủy quyền");
    } catch (err) {
      datLoiForm("Lưu thất bại: " + err.message);
      toast(err.message, true);
    } finally {
      const nutSau = $("[data-dx-luu]", goc);
      if (nutSau) nutSau.disabled = !dxCoQuyen("agent.dieu_khien");
    }
  });
  goc.addEventListener("tab:hien", nap);
  await nap();
}

window.GAN_TAB["ai-chinh-sach"] = (el) => ganChinhSachUyQuyen(el);

/* ---------- 2. Thẻ đề xuất trong hội thoại ---------- */

function dxDongHang(items) {
  return (items || []).map((it) => `<li>${esc(it.so_luong)} × ${esc(it.ten)}${it.don_gia != null ? ` — ${esc(dxTien(it.don_gia))}` : ""}</li>`).join("");
}

function dxTrangThaiDon(x) {
  if (!x) return "<p class=\"hint\">—</p>";
  const phan = [];
  if (x.trang_thai) phan.push(`<div><b>Trạng thái:</b> ${esc(x.trang_thai)}</div>`);
  if (x.items && x.items.length) phan.push(`<ul class="ctt__ds">${dxDongHang(x.items)}</ul>`);
  if (x.tong_tien != null) phan.push(`<div><b>Tổng:</b> ${esc(dxTien(x.tong_tien))}</div>`);
  if (x.nguoi_nhan) phan.push(`<div><b>Giao tới:</b> ${esc([x.nguoi_nhan, x.sdt, x.dia_chi].filter(Boolean).join(" · "))}</div>`);
  if (x.tra_kho && x.tra_kho.length) phan.push(`<div><b>Trả về kho:</b> ${esc(x.tra_kho.join(", "))}</div>`);
  if (x.ghi_chu) phan.push(`<div><b>Ghi chú:</b> ${esc(x.ghi_chu)}</div>`);
  return phan.join("") || "<p class=\"hint\">—</p>";
}

function dxKetQua(d) {
  if (d.trang_thai === "cho_xu_ly_thu_cong") {
    return `<p class="row__sub"><b>Chờ xử lý thủ công — chưa sửa đơn:</b> ${esc(d.loi || "")}</p>`;
  }
  if (d.trang_thai === "da_thuc_hien" && d.ket_qua) {
    const k = d.ket_qua;
    if (k.qua === "xu_ly_thu_cong") {
      const dongTC = [
        `<b>Đã xử lý thủ công bởi ${esc(k.boi || "?")}</b> (không tự động sửa ERPNext)`,
        k.ma_don ? `Mã đơn ${esc(k.ma_don)}` : "",
        k.ghi_chu ? `Ghi chú: ${esc(k.ghi_chu)}` : "",
        k.ma_tham_chieu ? `Mã tham chiếu: ${esc(k.ma_tham_chieu)}` : "",
      ].filter(Boolean);
      return `<p class="row__sub">${dongTC.join("<br>")}</p>`;
    }
    const dong = [
      k.ma_don ? `Mã đơn ${esc(k.ma_don)}` : "",
      k.qua === "man_don_hang" ? `Đã ${esc(k.viec || "xử lý")} ở màn Đơn hàng bởi ${esc(k.boi || "?")}` : "",
      k.can_huy_tay ? `⚠ ${esc(k.can_huy_tay)}` : "",
      k.can_hoan_tien ? `⚠ ${esc(k.can_hoan_tien)}` : "",
    ].filter(Boolean);
    return dong.length ? `<p class="row__sub">${dong.join("<br>")}</p>` : "";
  }
  if (d.trang_thai === "loi") return `<p class="row__sub"><b>Không thực hiện:</b> ${esc(d.loi || "")}</p>`;
  if (d.trang_thai === "tu_choi" && d.ly_do_tu_choi) return `<p class="row__sub"><b>Lý do từ chối:</b> ${esc(d.ly_do_tu_choi)}</p>`;
  return "";
}

/* Thẻ NỘI BỘ: phân biệt rõ với tin khách và tin đã gửi (17.10). */
function veTheDeXuat(d) {
  const dx = d.de_xuat || {};
  const cc = d.can_cu || {};
  const ai = [
    d.duyet_boi ? `duyệt bởi ${d.duyet_boi}` : "",
    d.tu_choi_boi ? `từ chối bởi ${d.tu_choi_boi}` : "",
  ].filter(Boolean).join(" · ");
  const ds = (mang) => (mang || []).map((x) => `<li>${esc(typeof x === "string" ? x : `${x.ten}: ${x.chi_tiet}`)}</li>`).join("");
  const nut = d.trang_thai === "cho_duyet"
    ? (d.duoc_duyet
      ? `<button type="button" class="btn btn--sm btn--go" data-dx-duyet="${esc(d.id)}">Phê duyệt</button>
         <button type="button" class="btn btn--sm btn--halt" data-dx-tu-choi="${esc(d.id)}" data-dx-loai="${esc(d.hanh_dong)}">Từ chối</button>`
      : `<span class="row__sub hint">Cần quyền ${esc((d.thieu_quyen || []).join(" + "))} để duyệt.</span>`)
    : d.trang_thai === "cho_xu_ly_thu_cong"
      ? (d.duoc_hoan_tat_thu_cong
        ? `<button type="button" class="btn btn--sm btn--go" data-dx-thu-cong="${esc(d.id)}">Xác nhận đã xử lý thủ công</button>`
        : `<span class="row__sub hint">Cần quyền ${esc((d.thieu_quyen || []).join(" + "))} để xác nhận xử lý thủ công.</span>`)
      : "";
  return `<div class="msg msg--dexuat" role="note" aria-label="Đề xuất hành động của AI — nội bộ">
    <div class="dx-the">
      <div class="dx-the__dau">
        <span class="dx-the__nhan">Đề xuất của AI · nội bộ, khách không thấy</span>
        <span class="tag tag--${DX_TAG[d.trang_thai] || "plain"}">${esc(d.nhan_trang_thai)}</span>
      </div>
      <b class="dx-the__tieu">${esc(dx.tieu_de || d.ten_hanh_dong)}</b>
      <p class="row__sub">${esc(dx.ly_do || "")}</p>
      <p class="row__sub"><b>Vì sao cần duyệt:</b> ${esc(d.ly_do_can_duyet)}</p>
      <div class="dx-the__hai">
        <div><h4 class="ctt__dau">Trước</h4>${dxTrangThaiDon(dx.truoc)}</div>
        <div><h4 class="ctt__dau">${d.hanh_dong === "sua_don" ? "Khách yêu cầu — chưa sửa đơn" : "Sau khi thực hiện"}</h4>${dxTrangThaiDon(dx.sau)}</div>
      </div>
      <h4 class="ctt__dau">Căn cứ hệ thống đã kiểm</h4>
      ${(cc.nguon || []).length ? `<ul class="ctt__ds">${ds(cc.nguon)}</ul>` : '<p class="hint">Không có.</p>'}
      ${(cc.rui_ro || []).length ? `<h4 class="ctt__dau">Rủi ro</h4><ul class="ctt__ds">${ds(cc.rui_ro)}</ul>` : ""}
      ${(cc.thieu || []).length ? `<h4 class="ctt__dau">Điều kiện còn thiếu</h4><ul class="ctt__ds">${ds(cc.thieu)}</ul>` : ""}
      ${dxKetQua(d)}
      <div class="msg__meta">
        <span>${esc([gioTin(d.tao_luc), "AI Agent", d.trang_thai === "cho_duyet" && d.het_han_luc
    ? "hết hạn " + gioTin(d.het_han_luc) : "", ai].filter(Boolean).join(" · "))}</span>
        ${d.message_id ? `<button type="button" class="msg__goc-nut" data-dx-can-cu="${esc(d.message_id)}">Xem căn cứ lượt trả lời</button>` : ""}
        ${nut}
      </div>
    </div>
  </div>`;
}

/* Từ chối BẢN NHÁP AI: bản nháp thành "Đã huỷ", không gửi được nữa. Không
 * xoá — lịch sử phải còn thấy AI đã soạn gì và ai đã bác. */
document.addEventListener("click", async (e) => {
  const nut = e.target.closest("[data-tu-choi-nhap]");
  if (!nut) return;
  const v = await hoiHop({
    tieu_de: "Từ chối bản nháp AI", nut: "Từ chối", nguy_hiem: true,
    phu: "Bản nháp sẽ không gửi cho khách. Bạn tự trả lời khách ở ô soạn bên dưới.",
    truong: [{ name: "ly_do", label: "Lý do (không bắt buộc)", type: "textarea", maxlength: 500 }],
  });
  if (v === null) return;
  try {
    await api(`/messages/${nut.dataset.tuChoiNhap}/tu-choi`, {
      method: "POST", body: JSON.stringify({ ly_do: v.ly_do || "" })
    });
    toast("Đã từ chối bản nháp");
  } catch (err) {
    toast(err.message, true);
  }
  if (state.openConv) await loadThread(state.openConv);
});

document.addEventListener("click", async (e) => {
  const duyet = e.target.closest("[data-dx-duyet]");
  const tuChoi = e.target.closest("[data-dx-tu-choi]");
  const thuCong = e.target.closest("[data-dx-thu-cong]");
  const canCu = e.target.closest("[data-dx-can-cu]");
  if (canCu) {
    state.chiTietTin = state.chiTietTin || new Set();
    state.chiTietTin.add(String(canCu.dataset.dxCanCu));
    if (state.openConv) await loadThread(state.openConv);
    return;
  }
  if (!duyet && !tuChoi && !thuCong) return;
  const nut = duyet || tuChoi || thuCong;
  try {
    if (duyet) {
      nut.disabled = true;
      const r = await api(`/ai-de-xuat/${duyet.dataset.dxDuyet}/duyet`, { method: "POST" });
      const choThuCong = r.trang_thai === "cho_xu_ly_thu_cong";
      toast(choThuCong ? `Chờ xử lý thủ công — chưa sửa đơn: ${r.loi || ""}`
        : r.ok ? "Đã duyệt và thực hiện" : `Đã duyệt nhưng không thực hiện được: ${r.loi || ""}`, !r.ok && !choThuCong);
    } else if (thuCong) {
      const v = await hoiHop({
        tieu_de: "Xác nhận đã xử lý thủ công",
        nut: "Xác nhận hoàn tất",
        phu: "Chỉ xác nhận sau khi bạn đã tự kiểm tra và sửa đơn trên sổ đơn / ERPNext. Hệ thống sẽ đối soát lại đơn nhưng KHÔNG tự sửa ERPNext.",
        truong: [
          { name: "ghi_chu", label: "Ghi chú kết quả đã xử lý (bắt buộc)", type: "textarea", required: true, maxlength: 1000 },
          { name: "ma_tham_chieu", label: "Mã tham chiếu / chứng từ ERP (nếu có)", maxlength: 120 },
        ],
      });
      if (v === null) return;
      const ghiChu = (v.ghi_chu || "").trim();
      if (ghiChu.length < 3) { toast("Cần ghi chú kết quả xử lý (tối thiểu 3 ký tự).", true); return; }
      nut.disabled = true;
      await api(`/ai-de-xuat/${thuCong.dataset.dxThuCong}/hoan-tat-thu-cong`, {
        method: "POST",
        body: JSON.stringify({ ghi_chu: ghiChu, ma_tham_chieu: (v.ma_tham_chieu || "").trim() }),
      });
      toast("Đã ghi nhận hoàn tất xử lý thủ công");
    } else {
      const canLyDo = tuChoi.dataset.dxLoai === "sua_don";
      const v = await hoiHop({
        tieu_de: "Từ chối đề xuất của AI", nut: "Từ chối", nguy_hiem: true,
        truong: [{ name: "ly_do", label: canLyDo ? "Lý do từ chối (bắt buộc)" : "Lý do (không bắt buộc)", type: "textarea", maxlength: 500 }],
      });
      if (v === null) return;
      if (canLyDo && !(v.ly_do || "").trim()) { toast("Cần lý do từ chối đề xuất sửa đơn.", true); return; }
      const r = await api(`/ai-de-xuat/${tuChoi.dataset.dxTuChoi}/tu-choi`, {
        method: "POST", body: JSON.stringify({ ly_do: v.ly_do || "" })
      });
      toast(r.canh_bao || "Đã từ chối đề xuất", !!r.canh_bao);
    }
  } catch (err) {
    toast(err.message, true);
  } finally {
    nut.disabled = false;
    if (state.openConv) await loadThread(state.openConv);
  }
});

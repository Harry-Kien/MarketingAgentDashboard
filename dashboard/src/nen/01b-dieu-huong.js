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
  "cc-tu-dong": "cc-tin-tu-dong",
};

/* Quyền để THẤY một tab — đủ MỘT quyền trong danh sách là thấy. Chỉ để
 * không mời người ta vào một màn toàn lỗi 403; chốt thật là `can_quyen`
 * ở máy chủ (agent/core/quyen.py), giấu ở đây không bảo vệ được gì. */
const QUYEN_TAB = {
  "bat-dau": ["cau_hinh.sua"],
  "sp-danh-sach": ["kho.doc"],
  "sp-khuyen-mai": ["khuyen_mai.doc"],
  "cv-ca-truc": ["cong_viec.doc"],
  "cv-danh-sach": ["cong_viec.doc"],
  "cc-nhan": ["cau_hinh.doc"],
  "cc-tin-tu-dong": ["dinh_tuyen.doc", "hoi_thoai.tra_loi", "tra_loi_nhanh.sua"],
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
  vanchuyen: ["van_chuyen.doc"],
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

/* Gắn mô-đun vào MỘT khe (tab hoặc `[data-gan]` bên trong tab), một lần.
 * Trả về chỗ vẽ VỪA gắn trong lời gọi này (null nếu không gắn gì) để `veTab`
 * biết khe nào mới tinh — xem chú thích ở đó. */
function ganKhe(o) {
  const id = o && o.dataset.gan;
  if (!id || o._daGan || GAN_LOI.has(id)) return null;
  const fn = window.GAN_TAB[id];
  if (typeof fn !== "function") return null;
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
    return null;
  }
  return cho;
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

/* ---- thanh tab cuộn ngang: tab đang chọn luôn nằm trong tầm nhìn ----
 *
 * Thanh tab tự cuộn trong nó ở khổ hẹp và GIẤU thanh cuộn (app.css). Đo trên
 * app thật 25.12.2026: "Cấu hình chung" có sáu tab, rộng 951px trong khung
 * 727px ở màn 1024 — tab "Điều phối hội thoại" khuất hẳn. Vào nó bằng địa
 * chỉ, thông báo hay nút "Cấu hình" thì thanh đứng yên ở đầu: trông như không
 * tab nào được chọn, và không có gì trên màn hình nói rằng còn tab nữa.
 *
 * Tính bằng toạ độ màn hình rồi cộng vào `scrollLeft`, không gọi
 * `scrollIntoView`: hàm ấy cuộn MỌI khung cha, kể cả trang — đổi tab lúc
 * đang đọc dở giữa trang là trang giật về đầu. */
function tabCuonToi(bar, nut, le = 40) {
  const k = bar.getBoundingClientRect();
  const n = nut.getBoundingClientRect();
  // Chừa `le` để tab kề bên ló ra: thấy được là còn tab, và bấm tiếp được.
  if (n.left < k.left + le) bar.scrollLeft = Math.max(0, bar.scrollLeft + n.left - k.left - le);
  else if (n.right > k.right - le) bar.scrollLeft += n.right - k.right + le;
}

/* Dấu hiệu NHÌN THẤY rằng thanh còn cuộn được: app.css làm mờ mép nào còn
 * nội dung khuất (`.tabbar.is-tran-trai` / `.is-tran-phai`). */
function tabDanhDauTran(bar) {
  const con = bar.scrollWidth - bar.clientWidth;
  bar.classList.toggle("is-tran-trai", con > 1 && bar.scrollLeft > 1);
  bar.classList.toggle("is-tran-phai", con > 1 && bar.scrollLeft < con - 1);
}

function tabDongBoThanh(v) {
  const bar = $(".tabbar", v);
  if (!bar) return;
  const nut = $(".tabbar__nut.is-on", bar);
  if (nut) tabCuonToi(bar, nut);
  tabDanhDauTran(bar);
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
  tabDongBoThanh(v);
  const o = document.getElementById(id);
  /* `tab:hien` là cho lần tab hiện LẠI (hợp đồng ở 00-gan-tab.js). Khe VỪA
     gắn trong nhịp này thì mô-đun đã tự tải lúc gắn; phát thêm sự kiện cho
     nó là mọi mô-đun tải dữ liệu HAI lần ở lần mở đầu — đo được hai lượt
     `/san-pham-quan-tri/bo-chon`, hai lượt `/khuyen-mai-quan-tri` liền nhau.
     Khung tab (`o`) thì vẫn luôn được báo: có mô-đun nghe ở đó. */
  const vuaGan = new Set([o, ...$$("[data-gan]", o)].map(ganKhe).filter(Boolean));
  o.dispatchEvent(new CustomEvent("tab:hien", { detail: { id } }));
  $$(".tab__gan", o).forEach((g) => {
    if (vuaGan.has(g)) return;
    g.dispatchEvent(new CustomEvent("tab:hien", { detail: { id: g.dataset.ganVao } }));
  });
}

/* MỘT chỗ đổi màn. `ten` là tên màn, tên màn cũ, hoặc id một tab. Trước
   đây logic này bị chép lại ở `moManKetNoi`, và mỗi bản chép là một chỗ có
   thể quên cập nhật khi thanh điều hướng đổi. `lamMoi = false` chỉ dành
   cho lúc dựng menu theo quyền: vòng làm mới đầu tiên chạy ngay sau đó. */
function doiMan(ten, tab, lamMoi = true, tuyChon = {}) {
  ten = MAN_CU[ten] || ten;
  if (tab) tab = MAN_CU[tab] || tab;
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
  bar.addEventListener("scroll", () => tabDanhDauTran(bar), { passive: true });
  /* Người dùng chuột không có cách nào kéo một thanh đã giấu thanh cuộn:
     lăn bánh xe trên thanh tab thì cuộn NGANG. Chỉ nhận khi thanh còn chỗ
     để đi theo hướng ấy — hết chỗ thì trả bánh xe lại cho trang. */
  bar.addEventListener("wheel", (e) => {
    if (e.ctrlKey || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
    const con = bar.scrollWidth - bar.clientWidth;
    if (con <= 1 || (e.deltaY < 0 ? bar.scrollLeft <= 0 : bar.scrollLeft >= con - 1)) return;
    e.preventDefault();
    bar.scrollLeft += e.deltaY;
  }, { passive: false });
});
/* Đổi cỡ cửa sổ / xoay máy: thanh vừa đủ thì bỏ dấu mờ, thiếu thì hiện lại. */
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("resize", () => {
    const v = $(".view.is-active");
    if (v) tabDongBoThanh(v);
  });
}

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

/* ---- menu tài khoản ở chân thanh bên ---- */
function _dongMenuTaiKhoan(traFocus = false) {
  const menu = $("#railTaiKhoanMenu"), nut = $("#railTaiKhoanNut");
  if (menu && !menu.hidden) menu.hidden = true;
  if (nut) {
    nut.setAttribute("aria-expanded", "false");
    if (traFocus) nut.focus();
  }
}

function _moMenuTaiKhoan(focusMuc) {
  const menu = $("#railTaiKhoanMenu"), nut = $("#railTaiKhoanNut");
  if (!menu || !nut) return;
  menu.hidden = false;
  nut.setAttribute("aria-expanded", "true");
  const muc = $$('[role="menuitem"]', menu);
  if (focusMuc === "first" && muc[0]) muc[0].focus();
  else if (focusMuc === "last" && muc[muc.length - 1]) muc[muc.length - 1].focus();
  else menu.focus();
}

document.addEventListener("keydown", (e) => {
  const menu = $("#railTaiKhoanMenu");
  if (!menu) return;
  if (e.target.closest("#railTaiKhoanNut") && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
    e.preventDefault(); _moMenuTaiKhoan(e.key === "ArrowUp" ? "last" : "first"); return;
  }
  if (menu.hidden) return;
  if (e.key === "Escape") { e.preventDefault(); _dongMenuTaiKhoan(true); return; }
  if (e.key === "Tab") { _dongMenuTaiKhoan(); return; }
  if (!e.target.closest("#railTaiKhoanMenu")) return;
  const muc = $$('[role="menuitem"]', menu), i = muc.indexOf(document.activeElement);
  const buoc = { ArrowDown: (i + 1) % muc.length, ArrowUp: (i - 1 + muc.length) % muc.length, Home: 0, End: muc.length - 1 };
  if (e.key in buoc) { e.preventDefault(); muc[buoc[e.key]]?.focus(); }
});

/* ---- thanh bên ở khổ hẹp: ẩn hẳn, mở bằng nút ☰ ở thanh trên ---- */
function dongMenuDiDong() {
  _dongMenuTaiKhoan();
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
  $$(".rail__item").forEach((b) => {
    b.hidden = !manDuocThay(b.dataset.view) || (b.dataset.view === "batdau" && !batDauCanHien());
  });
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
  if (ten === "vanchuyen" && typeof vcState !== "undefined" && vcState.openOrderId) {
    p.set("order", String(vcState.openOrderId));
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
  let tab = MAN_CU[segs[1]] || segs[1] || "";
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
  /* Bộ tab của chi tiết đơn KHÁC nhau giữa hai gói: gói mặc định (kho
     Postgres) có tong_quan / van_chuyen / erp; gói ERPNext có tong_quan /
     lich_su và tự khai `dhTabTuHash` (thuong-mai-erpnext/05a-don-chi-tiet.js).
     Ép chung một danh sách thì gói kia mất liên kết sâu tới tab, hoặc tệ hơn
     là nhận một tên tab nó không vẽ được. */
  const otab = typeof dhTabTuHash === "function"
    ? dhTabTuHash(otabRaw)
    : (["tong_quan", "van_chuyen", "erp"].includes(otabRaw) ? otabRaw : "tong_quan");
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
  if (truView !== "vanchuyen" || !giuIds.order) {
    if (typeof window.vcDongChiTietVanDon === "function") window.vcDongChiTietVanDon({ lichSu: "none" });
  }
  if (truView !== "sanpham") {
    if (typeof window.spDongNganSanPham === "function") window.spDongNganSanPham();
    if (typeof window.kmDongNganKhuyenMai === "function") window.kmDongNganKhuyenMai();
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
    if (typeof khDongChiTiet === "function") khDongChiTiet();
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
    } else if (r.view === "vanchuyen" && r.order && typeof window.vcMoChiTietVanDon === "function") {
      window.vcMoChiTietVanDon(r.order, { lichSu: "none" });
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

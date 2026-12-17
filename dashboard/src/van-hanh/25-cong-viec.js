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

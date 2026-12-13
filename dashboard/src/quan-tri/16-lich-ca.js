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
            ${c.sla_qua_han ? '<span class="pill pill--halt">Quá hạn SLA</span>' : ""}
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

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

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
      // Ở chế độ tệp cục bộ legacy, đọc tạm lượng tồn từ route cũ trước khi nâng cấp UI Đơn hàng GĐ3.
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

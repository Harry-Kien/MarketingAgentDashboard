/* ---------------- WP-CM-08 GĐ3: Form Tạo Đơn hàng (Mục 3.3) & Chỉnh sửa Đơn tại chỗ (Mục 3.4) ---------------- */

/* Helpers tích hợp với màn Hội thoại (03-hoi-thoai.js, 19-trach-nhiem.js, 01b-dieu-huong.js) */
function htHopLeTaoDon(c) {
  if (!c) return false;
  if (typeof laNhom === "function" && laNhom(c)) return false;
  if (c.la_phong_thu === true) return false;
  return String(c.channel || "").trim().toLowerCase() !== "phong_thu";
}

function coQuyenTaoDonHT() {
  return Boolean(
    state.toiQuyen
    && state.toiQuyen.has("hoi_thoai.doc")
    && state.toiQuyen.has("don.tao"),
  );
}

function coQuyenDocSanPhamHT() {
  return Boolean(state.toiQuyen && state.toiQuyen.has("kho.doc"));
}

function hienNutTaoDonHT(c) {
  return htHopLeTaoDon(c) && coQuyenTaoDonHT() && coQuyenDocSanPhamHT();
}

/* ---------------- vòng đời Modal Tạo Đơn & Sửa Đơn B1-Lean ---------------- */

const donForm = {
  mo: false,
  cheDo: "create", // create | edit
  khoaNguCanh: false,
  orderId: "",
  maDon: "",
  expectedRevision: 0,
  contactId: "",
  contactInfo: null, // { id, display_name, phone, address, addresses[], luuDiaChiDuoc }
  conversationId: "",
  conversationInfo: null, // { id, channel, nen_tang, customer_name }
  dsKhachTim: [],
  tuKhoaKhach: "",
  moGoiYKhach: false,
  timKhachTimer: null,
  timKhachSeq: 0,
  dangTimKhach: false,
  khachTen: "",
  khachSdt: "",
  khachDiaChi: "",
  ghiChu: "",
  amendReason: "",
  voucherCode: "",
  shippingFeeVnd: null, // null = chưa tính; tuyệt đối không tự đặt 0 khi API lỗi
  shippingDiscountVnd: 0,
  hangVanChuyen: null, // { hang, ten_hang, san_sang_tinh_phi, moi_truong, co_ngoai_le_phi_thu_cong, cho_phep_nhap_phi_thu_cong }
  nhapPhiThuCong: false,
  dangTinhPhiShip: false,
  phiShipKetQua: null, // { hang, ten_hang, phi_van_chuyen_vnd, khoi_luong_gram, ngay_du_kien_giao, van_tay }
  phiShipCanTinhLai: false,
  phiShipLoi: "",
  phiShipNguon: "none", // none | manual | api | ai_proposal
  deXuatAi: null, // { id, tieu_de, phi_de_xuat_vnd }
  deXuatItemsChoNap: null, // [{ item_code, ten, qty, don_gia }]
  daSuaTruong: { khachTen: false, khachSdt: false, khachDiaChi: false },
  items: [], // [{ item_code, item_name, image, stock_uom, price_list_rate_vnd, available_for_sale, hold_active, co_bin, qty }]
  danhMucSp: [],
  daTaiSp: false,
  dangTaiSp: false,
  tuKhoaSp: "",
  moGoiYSp: false,
  timSpTimer: null,
  timSpSeq: 0,
  quote: null, // response từ POST /bao-gia
  quoteDaXacNhan: false,
  quoteBiHuyDoSua: false,
  dangTinhQuote: false,
  loaiXacNhan: "manual", // manual | message
  ghiChuXacNhan: "",
  tinNhanXacNhanId: "",
  dsTinKhach: [],
  dangTaiTin: false,
  dangGui: false,
  idempotencyKey: "",
  vanTayLenh: "",
  loi: "",
  banGocSua: null,
  quayVeEl: null,
};

let donTaoModalEl = null;

function _donDatLaiState() {
  donForm.mo = false;
  donForm.cheDo = "create";
  donForm.khoaNguCanh = false;
  donForm.orderId = "";
  donForm.maDon = "";
  donForm.expectedRevision = 0;
  donForm.contactId = "";
  donForm.contactInfo = null;
  donForm.conversationId = "";
  donForm.conversationInfo = null;
  donForm.dsKhachTim = [];
  donForm.tuKhoaKhach = "";
  donForm.moGoiYKhach = false;
  clearTimeout(donForm.timKhachTimer);
  donForm.timKhachTimer = null;
  donForm.dangTimKhach = false;
  donForm.phienDiaChi = (donForm.phienDiaChi || 0) + 1;
  donForm.nguoiNhanDaSua = false;
  donForm.daSuaTruong = { khachTen: false, khachSdt: false, khachDiaChi: false };
  donForm.diaChiDaChon = "";
  donForm.loiDiaChi = "";
  donForm.khachTen = "";
  donForm.khachSdt = "";
  donForm.khachDiaChi = "";
  donForm.ghiChu = "";
  donForm.amendReason = "";
  donForm.voucherCode = "";
  donForm.shippingFeeVnd = null;
  donForm.shippingDiscountVnd = 0;
  donForm.nhapPhiThuCong = false;
  donForm.dangTinhPhiShip = false;
  donForm.phiShipKetQua = null;
  donForm.phiShipCanTinhLai = false;
  donForm.phiShipLoi = "";
  donForm.phiShipNguon = "none";
  donForm.deXuatAi = null;
  donForm.deXuatItemsChoNap = null;
  donForm.items = [];
  donForm.tuKhoaSp = "";
  donForm.moGoiYSp = false;
  clearTimeout(donForm.timSpTimer);
  donForm.timSpTimer = null;
  donForm.quote = null;
  donForm.quoteDaXacNhan = false;
  donForm.quoteBiHuyDoSua = false;
  donForm.dangTinhQuote = false;
  donForm.loaiXacNhan = "manual";
  donForm.ghiChuXacNhan = "";
  donForm.tinNhanXacNhanId = "";
  donForm.dsTinKhach = [];
  donForm.dangTaiTin = false;
  donForm.dangGui = false;
  donForm.idempotencyKey = "";
  donForm.vanTayLenh = "";
  donForm.loi = "";
  donForm.banGocSua = null;
}

function _donHuyHieuLucQuote(danhDau = true) {
  const tungCo = Boolean(donForm.quote);
  donForm.quote = null;
  donForm.quoteDaXacNhan = false;
  donForm.idempotencyKey = "";
  donForm.vanTayLenh = "";
  if (tungCo && danhDau) {
    donForm.quoteBiHuyDoSua = true;
  }
}

function _donCoHangVanChuyenTichHop() {
  return Boolean(donForm.hangVanChuyen && donForm.hangVanChuyen.san_sang_tinh_phi);
}

function _donChoPhepNhapPhiThuCong() {
  if (!donForm.hangVanChuyen) return false;
  if (!donForm.hangVanChuyen.san_sang_tinh_phi) return true;
  return Boolean(donForm.hangVanChuyen.co_ngoai_le_phi_thu_cong && donForm.nhapPhiThuCong);
}

function _donCoNgoaiLePhiThuCong() {
  return Boolean(donForm.hangVanChuyen && donForm.hangVanChuyen.co_ngoai_le_phi_thu_cong);
}

function _donVanTayPhiShip() {
  const dc = String(donForm.khachDiaChi || "").trim().toLowerCase();
  const ds = [...donForm.items]
    .map((x) => `${x.item_code}:${Number(x.qty || 0)}`)
    .sort()
    .join("|");
  return `${dc}#${ds}`;
}

function _donDanhDauDoiThongTinAnhHuongPhi() {
  if (donForm.phiShipNguon === "manual") return;
  if (donForm.phiShipKetQua) {
    donForm.phiShipCanTinhLai = _donVanTayPhiShip() !== donForm.phiShipKetQua.van_tay;
  } else if (donForm.phiShipNguon === "ai_proposal" && donForm.shippingFeeVnd != null) {
    donForm.phiShipCanTinhLai = true;
  }
}

async function _donTaiCauHinhVanChuyen() {
  try {
    const kq = await api("/don-hang-thuong-mai/van-chuyen/cau-hinh-hien-tai");
    donForm.hangVanChuyen = kq;
    if (!kq?.san_sang_tinh_phi && donForm.shippingFeeVnd == null && donForm.phiShipNguon === "none") {
      donForm.phiShipNguon = "manual";
    }
    _donVeGiaoDienHienHanh(true);
  } catch {
    donForm.hangVanChuyen = null;
  }
}

async function _donTinhPhiVanChuyen() {
  if (donForm.dangTinhPhiShip || donForm.dangGui) return;
  donForm.phiShipLoi = "";
  const dc = String(donForm.khachDiaChi || "").trim();
  if (!dc) {
    donForm.phiShipLoi = "Vui lòng nhập địa chỉ giao hàng trước khi tính phí vận chuyển.";
    _donVeGiaoDienHienHanh(true);
    return;
  }
  if (!donForm.items.length) {
    donForm.phiShipLoi = "Vui lòng chọn ít nhất 1 sản phẩm trước khi tính phí vận chuyển.";
    _donVeGiaoDienHienHanh(true);
    return;
  }
  donForm.dangTinhPhiShip = true;
  _donVeGiaoDienHienHanh(true);
  try {
    const tamTinh = donForm.items.reduce((s, x) => s + Number(x.price_list_rate_vnd || 0) * Number(x.qty || 0), 0);
    const body = {
      khach_dia_chi: dc,
      items: donForm.items.map((x) => ({ item_code: x.item_code, qty: Number(x.qty || 1) })),
      gia_tri_don_vnd: Math.max(0, Math.round(tamTinh)),
      thu_ho_cod_vnd: Math.max(0, Math.round(tamTinh)),
    };
    if (donForm.cheDo === "edit" && donForm.orderId) body.order_id = donForm.orderId;
    const kq = await api("/don-hang-thuong-mai/van-chuyen/tinh-phi", {
      method: "POST",
      body: JSON.stringify(body),
    });
    const rawPhi = kq.phi_van_chuyen_vnd ?? kq.phi_vnd;
    const phiMoi = Number(rawPhi);
    if (rawPhi == null || !Number.isFinite(phiMoi) || phiMoi < 0) {
      throw new Error("Hãng vận chuyển không trả về mức phí hợp lệ.");
    }
    donForm.shippingFeeVnd = Math.round(phiMoi);
    donForm.nhapPhiThuCong = false;
    donForm.phiShipNguon = "api";
    donForm.phiShipCanTinhLai = false;
    donForm.phiShipKetQua = {
      hang: kq.don_vi || kq.hang || "",
      ten_hang: kq.ten_hang || (kq.don_vi ? String(kq.don_vi).toUpperCase() : ""),
      phi_van_chuyen_vnd: donForm.shippingFeeVnd,
      khoi_luong_gram: Number(kq.tong_khoi_luong_gram || kq.khoi_luong_gram || 0),
      ngay_du_kien_giao: kq.ngay_du_kien_giao || null,
      van_tay: _donVanTayPhiShip(),
    };
    _donHuyHieuLucQuote(true);
    toast(`Đã tính phí vận chuyển: ${vnd0(donForm.shippingFeeVnd)}.`);
  } catch (err) {
    // Tuyệt đối không đặt phí vận chuyển bằng 0 khi API gặp lỗi; đánh dấu phí cũ không hợp lệ nếu từng tính
    if (donForm.phiShipKetQua || donForm.shippingFeeVnd != null) {
      donForm.phiShipCanTinhLai = true;
    }
    donForm.phiShipLoi = err?.message || "Không tính được phí vận chuyển từ hãng.";
  } finally {
    donForm.dangTinhPhiShip = false;
    _donVeGiaoDienHienHanh(true);
  }
}

function _donNapItemsTuDeXuatAi() {
  const cho = donForm.deXuatItemsChoNap;
  if (!Array.isArray(cho) || !cho.length) return;
  const mapSp = new Map((donForm.danhMucSp || []).map((s) => [String(s.item_code).toLowerCase(), s]));
  const dsMoi = [];
  for (const raw of cho) {
    const ma = String(raw.item_code || raw.ma || "").trim();
    const ten = String(raw.item_name || raw.ten || ma).trim();
    const sl = Math.max(1, Math.round(Number(raw.qty ?? raw.so_luong ?? 1)));
    let sp = ma ? mapSp.get(ma.toLowerCase()) : null;
    if (!sp && ten) {
      const tk = khongDau(ten);
      sp = (donForm.danhMucSp || []).find((x) => khongDau(x.item_name || "") === tk || khongDau(x.item_name || "").includes(tk));
    }
    if (sp) {
      dsMoi.push({
        item_code: sp.item_code,
        item_name: sp.item_name || sp.item_code,
        image: sp.image || "",
        stock_uom: sp.stock_uom || "Cái",
        price_list_rate_vnd: Number(sp.gia_ban_vnd || raw.don_gia || 0),
        available_for_sale: Number(sp.available_for_sale || 0),
        hold_active: Boolean(sp.hold_active),
        co_bin: Boolean(sp.co_bin),
        qty: sl,
      });
    } else if (ma) {
      dsMoi.push({
        item_code: ma,
        item_name: ten || ma,
        image: "",
        stock_uom: "Cái",
        price_list_rate_vnd: Number(raw.don_gia || 0),
        available_for_sale: sl,
        hold_active: false,
        co_bin: true,
        qty: sl,
      });
    }
  }
  if (dsMoi.length) donForm.items = dsMoi;
  donForm.deXuatItemsChoNap = null;
}

function _donChuoiThuongMaiHienTai() {
  const ds = [...donForm.items]
    .map((x) => `${x.item_code}:${Number(x.qty || 0)}`)
    .sort()
    .join("|");
  const vc = String(donForm.voucherCode || "").trim().toUpperCase();
  const fee = Number(donForm.shippingFeeVnd || 0);
  const disc = Number(donForm.shippingDiscountVnd || 0);
  return `${ds}#${vc}#${fee}#${disc}`;
}

function _donCoThayDoiThuongMaiKhiSua() {
  if (donForm.cheDo !== "edit" || !donForm.banGocSua) return true;
  return _donChuoiThuongMaiHienTai() !== donForm.banGocSua.chuoiThuongMai;
}

function _donCoDuLieuDangNhap() {
  if (!donForm.mo || donForm.cheDo !== "create") return false;
  return Boolean(
    donForm.items.length > 0
    || donForm.voucherCode.trim()
    || Number(donForm.shippingFeeVnd || 0) > 0
    || donForm.ghiChu.trim()
    || donForm.ghiChuXacNhan.trim(),
  );
}

function _donGopDanhMucSp(dsMoi) {
  if (!Array.isArray(dsMoi) || !dsMoi.length) return;
  const map = new Map((donForm.danhMucSp || []).map((x) => [x.item_code, x]));
  for (const sp of dsMoi) {
    if (sp && sp.item_code) map.set(sp.item_code, sp);
  }
  donForm.danhMucSp = [...map.values()];
}

function _donDatHenTimSanPhamServer(tuKhoa) {
  clearTimeout(donForm.timSpTimer);
  const tk = String(tuKhoa || "").trim();
  if (!tk) return;
  const seq = ++donForm.timSpSeq;
  donForm.timSpTimer = setTimeout(async () => {
    try {
      const kq = await api(`/kho-quan-tri/ton-kho?limit=50&offset=0&q=${encodeURIComponent(tk)}`);
      if (seq !== donForm.timSpSeq || !donForm.mo) return;
      _donGopDanhMucSp(kq?.items || []);
      if (donForm.moGoiYSp) _donVeGiaoDienHienHanh(true);
    } catch { /* giữ kết quả lọc bộ nhớ đệm nếu truy vấn gợi ý bị gián đoạn */ }
  }, 150);
}

async function _donDamBaoDanhMucSp(batBuoc = false) {
  if (donForm.dangTaiSp || (donForm.daTaiSp && !batBuoc)) return;
  donForm.dangTaiSp = true;
  try {
    const kq = await api("/kho-quan-tri/ton-kho?limit=200&offset=0");
    _donGopDanhMucSp(Array.isArray(kq?.items) ? kq.items : []);
    donForm.daTaiSp = true;
    _donNapItemsTuDeXuatAi();
  } catch (e) {
    donForm.loi = e.message || "Không tải được danh sách sản phẩm từ kho ERPNext.";
  } finally {
    donForm.dangTaiSp = false;
    _donVeGiaoDienHienHanh(true);
  }
}

async function _donTaiChiTietKhach(contactId, dienNguoiNhan = false) {
  if (!contactId || !coQuyen("khach.doc")) return;
  const phien = donForm.phienDiaChi;
  try {
    const ct = await api(`/contacts/${encodeURIComponent(contactId)}`);
    if (!donForm.mo || donForm.contactId !== contactId || phien !== donForm.phienDiaChi) return;
    const prof = ct.profile || {};
    const dcTho = String(prof.dia_chi || prof.address || prof.shipping_address || "").trim();
    const dc = !ct.pii_masked && !ct.an_noi_dung && !dcTho.includes("*") ? dcTho : "";
    const convs = (ct.conversations || []).filter(cv => cv.channel !== "phong_thu" && Number(cv.thread_type || 0) !== 1);
    donForm.contactInfo = {
      id: String(ct.id), display_name: ct.display_name || "Khách hàng",
      phone: !ct.pii_masked && !ct.an_noi_dung ? ct.phone || "" : "",
      address: dc, conversations: convs,
      addresses: (ct.addresses || []).filter(a => !a.pii_masked && ![a.receiver_name,a.receiver_phone,a.full_address].some(v => String(v || "").includes("*"))),
      luuDiaChiDuoc: coQuyen("khach.sua") && !ct.pii_masked && !ct.an_noi_dung && ct.status === "active",
    };
    donForm.loiDiaChi = "";
    if (dienNguoiNhan && donForm.cheDo === "create") {
      const macDinh = donForm.contactInfo.addresses.find((a) => a.is_default);
      const daSua = donForm.daSuaTruong || {};
      if (macDinh && !donForm.nguoiNhanDaSua) {
        _donDienDiaChi(macDinh.id);
      } else {
        const sdtNguon = (macDinh && macDinh.receiver_phone) || donForm.contactInfo.phone || "";
        const dcNguon = (macDinh && macDinh.full_address) || dc || "";
        const tenNguon = (macDinh && macDinh.receiver_name) || ct.display_name || "";
        if (!daSua.khachTen && !donForm.khachTen && tenNguon) donForm.khachTen = String(tenNguon);
        if (!daSua.khachSdt && !donForm.khachSdt && sdtNguon) donForm.khachSdt = String(sdtNguon);
        if (!daSua.khachDiaChi && !donForm.khachDiaChi && dcNguon) {
          donForm.khachDiaChi = String(dcNguon);
          _donDanhDauDoiThongTinAnhHuongPhi();
        }
      }
    }
    _donVeGiaoDienHienHanh(true);
  } catch(e) {
    if (donForm.contactId !== contactId || phien !== donForm.phienDiaChi) return;
    donForm.loiDiaChi = e.message;
    _donVeGiaoDienHienHanh(true);
  }
}
function _donDienDiaChi(id) {
  const a = donForm.contactInfo?.addresses?.find(x => x.id === id);
  donForm.diaChiDaChon = a ? a.id : "";
  if (!a) return;
  donForm.khachTen = a.receiver_name || donForm.contactInfo?.display_name || donForm.khachTen;
  donForm.khachSdt = a.receiver_phone || donForm.contactInfo?.phone || donForm.khachSdt;
  donForm.khachDiaChi = a.full_address || "";
  _donDanhDauDoiThongTinAnhHuongPhi();
}
async function _donLuuDiaChiMoi() {
  if (!donForm.contactInfo?.luuDiaChiDuoc) return;
  const id = donForm.contactId, phien = donForm.phienDiaChi;
  const r = await khSuaDiaChi(id,null,{receiver_name:donForm.khachTen,receiver_phone:donForm.khachSdt,street_address:donForm.khachDiaChi});
  if (r && id === donForm.contactId && phien === donForm.phienDiaChi) await _donTaiChiTietKhach(id,false);
}

async function _donTaiTinNhanKhach() {
  if (!donForm.conversationId || !coQuyen("hoi_thoai.doc")) {
    donForm.dsTinKhach = [];
    return;
  }
  donForm.dangTaiTin = true;
  _donVeGiaoDienHienHanh();
  try {
    const cv = await api(`/inbox/conversations/${encodeURIComponent(donForm.conversationId)}`);
    if (!donForm.contactId && cv.contact_id) {
      donForm.contactId = String(cv.contact_id);
      _donTaiChiTietKhach(donForm.contactId, donForm.cheDo === "create");
    }
    donForm.conversationInfo = {
      id: String(cv.id),
      channel: cv.channel,
      nen_tang: cv.nen_tang || cv.channel,
      customer_name: cv.customer_name,
    };
    const mocQuote = donForm.quote?.created_at ? new Date(donForm.quote.created_at).getTime() : 0;
    const ds = (cv.messages || [])
      .filter((m) => m.role === "customer" && String(m.content || "").trim())
      .slice(-15)
      .reverse()
      .map((m) => ({
        id: String(m.id),
        content: String(m.content || "").trim(),
        created_at: m.created_at,
        hopThoiDiemQuote: mocQuote > 0 ? (new Date(m.created_at).getTime() >= mocQuote) : false,
      }));
    donForm.dsTinKhach = ds;
    const hopLeDau = ds.find((m) => m.hopThoiDiemQuote);
    if (hopLeDau && !donForm.tinNhanXacNhanId) {
      donForm.tinNhanXacNhanId = hopLeDau.id;
    }
  } catch {
    donForm.dsTinKhach = [];
  } finally {
    donForm.dangTaiTin = false;
    _donVeGiaoDienHienHanh();
  }
}

async function _donTimKhachAutocomplete(tuKhoa = "", moPopup = false) {
  if (!coQuyen("khach.doc")) return;
  const seq = ++donForm.timKhachSeq;
  donForm.dangTimKhach = true;
  const q = String(tuKhoa || "").trim();
  try {
    const ds = await api(`/contacts?limit=20&q=${encodeURIComponent(q)}`);
    if (seq !== donForm.timKhachSeq || !donForm.mo) return;
    donForm.dsKhachTim = Array.isArray(ds) ? ds : [];
    if (moPopup) donForm.moGoiYKhach = true;
  } catch {
    if (seq === donForm.timKhachSeq) donForm.dsKhachTim = [];
  } finally {
    if (seq === donForm.timKhachSeq) {
      donForm.dangTimKhach = false;
      _donVeGiaoDienHienHanh(true);
    }
  }
}

function _donDatHenTimKhach(tuKhoa) {
  clearTimeout(donForm.timKhachTimer);
  donForm.timKhachTimer = setTimeout(() => {
    _donTimKhachAutocomplete(tuKhoa, true);
  }, 180);
}

function _donChonKhachTuGoiY(contactId) {
  const id = String(contactId || "").trim();
  const khTim = (donForm.dsKhachTim || []).find((c) => String(c.id) === id);
  donForm.phienDiaChi = (donForm.phienDiaChi || 0) + 1;
  donForm.nguoiNhanDaSua = false;
  donForm.daSuaTruong = { khachTen: false, khachSdt: false, khachDiaChi: false };
  donForm.diaChiDaChon = "";
  donForm.khachTen = "";
  donForm.khachSdt = "";
  donForm.khachDiaChi = "";
  donForm.conversationId = "";
  donForm.conversationInfo = null;
  donForm.dsTinKhach = [];
  donForm.loaiXacNhan = "manual";
  donForm.contactId = id;
  donForm.contactInfo = khTim ? {
    id,
    display_name: khTim.display_name || "Khách hàng",
    phone: khTim.phone && !String(khTim.phone).includes("*") ? String(khTim.phone) : "",
    address: "",
    addresses: [],
    conversations: [],
    luuDiaChiDuoc: false,
  } : null;
  if (khTim) {
    if (khTim.display_name) donForm.khachTen = String(khTim.display_name);
    if (khTim.phone && !String(khTim.phone).includes("*")) donForm.khachSdt = String(khTim.phone);
  }
  donForm.tuKhoaKhach = "";
  donForm.moGoiYKhach = false;
  clearTimeout(donForm.timKhachTimer);
  donForm.timKhachTimer = null;
  donForm.loi = "";
  _donDanhDauDoiThongTinAnhHuongPhi();
  _donHuyHieuLucQuote(true);
  _donVeGiaoDienHienHanh();
  if (id) _donTaiChiTietKhach(id, true);
}

function _donBoChonKhach() {
  donForm.phienDiaChi = (donForm.phienDiaChi || 0) + 1;
  donForm.contactId = "";
  donForm.contactInfo = null;
  donForm.conversationId = "";
  donForm.conversationInfo = null;
  donForm.diaChiDaChon = "";
  donForm.tuKhoaKhach = "";
  donForm.moGoiYKhach = true;
  _donHuyHieuLucQuote(true);
  _donVeGiaoDienHienHanh();
  const inp = $("#donTaoTimKhach");
  if (inp) inp.focus();
}

function _donLocGoiYSp(tuKhoa) {
  const tk = khongDau(tuKhoa || "").trim();
  const ds = donForm.danhMucSp || [];
  const kq = !tk
    ? ds.slice(0, 20)
    : ds.filter((sp) => khongDau(`${sp.item_code} ${sp.item_name}`).includes(tk)).slice(0, 25);
  return kq;
}

function _donThemHoacTangSp(itemCode) {
  const sp = (donForm.danhMucSp || []).find((x) => x.item_code === itemCode);
  if (!sp) return;
  if (sp.trang_thai_kinh_doanh === "ngung_ban") {
    toast(`Sản phẩm ${sp.item_code} đã ngừng bán.`, true);
    return;
  }
  if (!sp.co_gia || sp.gia_ban_vnd == null) {
    toast(`Sản phẩm ${sp.item_code} chưa thiết lập giá bán hợp lệ.`, true);
    return;
  }
  if (sp.hold_active) {
    toast(`Sản phẩm ${sp.item_code} đang bị khóa kiểm kê (Stock Hold), chưa thể bán.`, true);
    return;
  }
  const khaDung = Number(sp.available_for_sale || 0);
  const dongCu = donForm.items.find((x) => x.item_code === itemCode);
  const choPhepTrongSua = donForm.cheDo === "edit" && donForm.banGocSua?.soLuongTheoSku?.[itemCode] || 0;
  const tranKhaDung = khaDung + choPhepTrongSua;
  if (tranKhaDung <= 0) {
    toast(`Sản phẩm ${sp.item_code} đã hết tồn khả dụng.`, true);
    return;
  }

  if (dongCu) {
    if (dongCu.qty + 1 > tranKhaDung) {
      toast(`Số lượng vượt tồn khả dụng (${num(tranKhaDung)}) của ${sp.item_code}.`, true);
      return;
    }
    dongCu.qty += 1;
  } else {
    donForm.items.push({
      item_code: sp.item_code,
      item_name: sp.item_name || sp.item_code,
      image: sp.image || "",
      stock_uom: sp.stock_uom || "Cái",
      price_list_rate_vnd: Number(sp.gia_ban_vnd || 0),
      available_for_sale: khaDung,
      hold_active: Boolean(sp.hold_active),
      co_bin: Boolean(sp.co_bin),
      qty: 1,
    });
  }
  donForm.tuKhoaSp = "";
  donForm.moGoiYSp = false;
  clearTimeout(donForm.timSpTimer);
  donForm.timSpTimer = null;
  donForm.loi = "";
  _donDanhDauDoiThongTinAnhHuongPhi();
  _donHuyHieuLucQuote(true);
  _donVeGiaoDienHienHanh();
}

/* ---------------- Tính báo giá sống & Thực thi Lưu đơn ---------------- */

function _donKiemTraHopLePhiShip() {
  const coHang = _donCoHangVanChuyenTichHop();
  const nhapTay = _donChoPhepNhapPhiThuCong();
  if (coHang && !nhapTay) {
    if (donForm.phiShipCanTinhLai) {
      return "Địa chỉ hoặc sản phẩm vừa thay đổi làm phí vận chuyển cũ không còn hợp lệ. Vui lòng bấm «Tính lại phí vận chuyển».";
    }
    if (donForm.shippingFeeVnd == null) {
      return "Vui lòng bấm «Tính phí vận chuyển» trước khi tính tổng tiền.";
    }
  }
  const fee = donForm.shippingFeeVnd == null ? 0 : Number(donForm.shippingFeeVnd);
  const disc = Number(donForm.shippingDiscountVnd || 0);
  if (!Number.isInteger(fee) || fee < 0) return "Phí vận chuyển phải là số nguyên không âm (VND).";
  if (!Number.isInteger(disc) || disc < 0) return "Giảm phí vận chuyển không hợp lệ.";
  if (disc > fee) return "Giảm phí vận chuyển không được lớn hơn phí vận chuyển.";
  return "";
}

/* Máy chủ từ chối báo giá vì phí gửi lên lệch phí nó tự hỏi lại hãng (phí từ đề xuất AI, hoặc
 * giá trên form đã cũ so với ERPNext nên hãng tính bảo hiểm khác). Bấm «Tính lại phí» ở đây vô
 * ích: form gửi lại đúng tham số cũ và nhận lại đúng số cũ — người dùng kẹt trong vòng lặp. Nên
 * nhận luôn số hãng vừa tính, HIỆN cả hai số, và để người dùng tự bấm tính tổng tiền lại.
 * Rẽ theo MÃ lỗi, không theo câu chữ. Trả chuỗi rỗng nếu không phải lỗi này. */
function _donNhanPhiHangTuLoiBaoGia(err) {
  const ct = (err && typeof err.chi_tiet === "object" && err.chi_tiet) ? err.chi_tiet : {};
  if (String(ct.ma_loi || "") !== "SHIPPING_FEE_NOT_CARRIER_CALCULATED") return "";
  const them = (ct.chi_tiet && typeof ct.chi_tiet === "object") ? ct.chi_tiet : {};
  const phiHang = them.phi_hang_tinh_vnd;
  if (!Number.isInteger(phiHang) || phiHang < 0) return "";
  const phiCu = donForm.shippingFeeVnd;
  donForm.shippingFeeVnd = phiHang;
  donForm.nhapPhiThuCong = false;
  donForm.phiShipNguon = "api";
  donForm.phiShipCanTinhLai = false;
  donForm.phiShipLoi = "";
  donForm.phiShipKetQua = {
    hang: them.don_vi || "",
    ten_hang: them.don_vi ? String(them.don_vi).toUpperCase() : "",
    phi_van_chuyen_vnd: phiHang,
    khoi_luong_gram: 0,
    ngay_du_kien_giao: null,
    van_tay: _donVanTayPhiShip(),
  };
  // Báo giá cũ (nếu còn) được tính với phí cũ: không được dùng nó để lưu đơn với phí vừa đổi.
  _donHuyHieuLucQuote(true);
  const cu = phiCu == null ? "chưa có" : vnd0(phiCu);
  return `Phí vận chuyển trên form (${cu}) không khớp phí hãng tính cho địa chỉ và sản phẩm này. `
    + `Đã cập nhật theo hãng: ${vnd0(phiHang)}. Vui lòng kiểm tra rồi bấm «Tính tổng tiền & ưu đãi» lại.`;
}

async function _donTinhBaoGia() {
  if (donForm.dangTinhQuote || donForm.dangGui) return;
  donForm.loi = "";

  if (donForm.cheDo === "create" && !donForm.contactId && !donForm.conversationId) {
    donForm.loi = "Vui lòng tìm và chọn khách hàng trước khi tính tổng tiền.";
    _donVeGiaoDienHienHanh();
    return;
  }
  if (!donForm.items.length) {
    donForm.loi = "Vui lòng chọn ít nhất 1 sản phẩm vào đơn hàng.";
    _donVeGiaoDienHienHanh();
    return;
  }
  for (const it of donForm.items) {
    if (!Number.isInteger(Number(it.qty)) || Number(it.qty) < 1) {
      donForm.loi = `Số lượng của ${it.item_code} phải là số nguyên dương (≥ 1).`;
      _donVeGiaoDienHienHanh();
      return;
    }
  }
  const loiShip = _donKiemTraHopLePhiShip();
  if (loiShip) {
    donForm.loi = loiShip;
    _donVeGiaoDienHienHanh();
    return;
  }

  donForm.dangTinhQuote = true;
  _donVeGiaoDienHienHanh();

  try {
    const phiGui = donForm.shippingFeeVnd == null ? 0 : Number(donForm.shippingFeeVnd);
    const body = {
      items: donForm.items.map((x) => ({ item_code: x.item_code, qty: Number(x.qty) })),
      voucher_code: donForm.voucherCode.trim() || null,
      shipping_fee_vnd: phiGui,
      shipping_discount_vnd: Number(donForm.shippingDiscountVnd || 0),
    };
    if (donForm.cheDo === "edit") {
      body.target_order_id = donForm.orderId;
    } else {
      if (donForm.conversationId) body.conversation_id = donForm.conversationId;
      if (donForm.contactId) body.contact_id = donForm.contactId;
    }
    // Máy chủ tự hỏi lại hãng bằng địa chỉ này để kiểm phí vận chuyển gửi lên; thiếu thì người
    // không có ngoại lệ nhập phí tay bị từ chối báo giá.
    const dcBaoGia = String(donForm.khachDiaChi || "").trim();
    if (dcBaoGia) body.khach_dia_chi = dcBaoGia;

    const kq = await api("/don-hang-thuong-mai/bao-gia", {
      method: "POST",
      body: JSON.stringify(body),
    });
    donForm.quote = kq;
    donForm.quoteDaXacNhan = false;
    donForm.quoteBiHuyDoSua = false;
    donForm.tinNhanXacNhanId = "";
    if (!donForm.contactId && kq.contact_id) donForm.contactId = String(kq.contact_id);
    if (donForm.conversationId && coQuyen("hoi_thoai.doc")) {
      await _donTaiTinNhanKhach();
    }
    toast("Đã kiểm tra giá, ưu đãi và tồn kho thành công.");
  } catch (err) {
    const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { thongDiep: err?.message || "Không tính được tổng tiền đơn hàng." };
    donForm.loi = _donNhanPhiHangTuLoiBaoGia(err) || pt.thongDiep;
  } finally {
    donForm.dangTinhQuote = false;
    _donVeGiaoDienHienHanh();
  }
}

async function _donDamBaoXacNhanBaoGia() {
  if (!donForm.quote || !donForm.quote.quote_token) {
    throw new Error("Vui lòng bấm «Tính tổng tiền & ưu đãi» trước khi xác nhận đơn hàng.");
  }
  if (donForm.quoteDaXacNhan) return;

  const payload = {};
  if (donForm.conversationId) payload.conversation_id = donForm.conversationId;
  if (donForm.loaiXacNhan === "message") {
    if (!donForm.tinNhanXacNhanId) {
      throw new Error("Vui lòng chọn tin nhắn xác nhận của khách hàng hoặc chuyển sang ghi chú xác nhận của nhân viên.");
    }
    payload.confirmation_message_id = donForm.tinNhanXacNhanId;
  } else {
    const note = String(donForm.ghiChuXacNhan || "").trim();
    if (note.length < 5) {
      throw new Error("Vui lòng nhập ghi chú xác nhận của khách hàng tối thiểu 5 ký tự.");
    }
    payload.manual_confirmation_note = note;
  }

  await api(`/don-hang-thuong-mai/bao-gia/${encodeURIComponent(donForm.quote.quote_token)}/xac-nhan`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
  donForm.quoteDaXacNhan = true;
}

function _donVanTayLenh(kieuLuu, ten, sdt, dc) {
  return JSON.stringify({
    kieuLuu,
    orderId: donForm.orderId,
    rev: donForm.expectedRevision,
    qt: donForm.quote?.quote_token || "",
    ten: String(ten || "").trim(),
    sdt: String(sdt || "").trim(),
    dc: String(dc || "").trim(),
    ghiChu: String(donForm.ghiChu || "").trim(),
    lyDo: String(donForm.amendReason || "").trim(),
  });
}

async function _donGuiLuu(kieuLuu) {
  // kieuLuu: 'truc_tiep' | 'sua_giao_hang' | 'sua_san_pham'
  if (donForm.dangGui || donForm.dangTinhQuote) return;
  donForm.loi = "";

  const ten = String(donForm.khachTen || "").trim();
  const sdt = String(donForm.khachSdt || "").trim();
  const dc = String(donForm.khachDiaChi || "").trim();
  if (donForm.cheDo === "create" && !donForm.contactId && !donForm.conversationId) {
    donForm.loi = "Vui lòng tìm và chọn khách hàng.";
    _donVeGiaoDienHienHanh();
    return;
  }
  if (!ten || !sdt || !dc) {
    donForm.loi = "Vui lòng nhập đầy đủ họ tên, số điện thoại và địa chỉ người nhận.";
    _donVeGiaoDienHienHanh();
    return;
  }

  if (donForm.cheDo === "edit") {
    if (String(donForm.amendReason || "").trim().length < 3) {
      donForm.loi = "Vui lòng nhập lý do chỉnh sửa đơn tối thiểu 3 ký tự.";
      _donVeGiaoDienHienHanh();
      return;
    }
  }

  const canQuote = kieuLuu !== "sua_giao_hang";
  if (canQuote) {
    const loiShip = _donKiemTraHopLePhiShip();
    if (loiShip) {
      donForm.loi = loiShip;
      _donVeGiaoDienHienHanh();
      return;
    }
  }
  if (canQuote && (!donForm.quote || !donForm.quote.quote_token)) {
    donForm.loi = donForm.quoteBiHuyDoSua
      ? "Thông tin sản phẩm, voucher hoặc phí vận chuyển đã thay đổi. Vui lòng bấm «Tính tổng tiền & ưu đãi» lại trước khi xác nhận."
      : "Vui lòng bấm «Tính tổng tiền & ưu đãi» trước khi xác nhận đơn hàng.";
    _donVeGiaoDienHienHanh();
    return;
  }

  donForm.dangGui = true;
  _donVeGiaoDienHienHanh();

  let daLuuTreo = false;
  try {
    if (canQuote) {
      await _donDamBaoXacNhanBaoGia();
    }

    const vanTay = _donVanTayLenh(kieuLuu, ten, sdt, dc);
    if (!donForm.idempotencyKey || donForm.vanTayLenh !== vanTay) {
      donForm.idempotencyKey = kieuLuu === "truc_tiep" && donForm.quote?.quote_token
        ? `cmd:direct_confirm:${donForm.quote.quote_token}`
        : dhSinhIdempotencyKey(`don-${kieuLuu}`);
      donForm.vanTayLenh = vanTay;
    }

    const cmdType = (kieuLuu === "sua_giao_hang" || kieuLuu === "sua_san_pham") ? "amend_order" : "confirm_order";
    dhLuuLenhTreo({
      idempotency_key: donForm.idempotencyKey,
      quote_token: donForm.quote?.quote_token || "",
      order_id: donForm.orderId || "",
      ma_don: donForm.maDon || "",
      command_type: cmdType,
      la_tao_truc_tiep: kieuLuu === "truc_tiep",
    });
    daLuuTreo = true;

    let kq = null;
    if (kieuLuu === "truc_tiep") {
      kq = await api("/don-hang-thuong-mai/xac-nhan-truc-tiep", {
        method: "POST",
        body: JSON.stringify({
          quote_token: donForm.quote.quote_token,
          khach_ten: ten,
          khach_sdt: sdt,
          khach_dia_chi: dc,
          ghi_chu: donForm.ghiChu.trim() || null,
          conversation_id: donForm.conversationId || null,
          idempotency_key: donForm.idempotencyKey,
        }),
      });
    } else if (kieuLuu === "sua_giao_hang") {
      kq = await api(`/don-hang-thuong-mai/${encodeURIComponent(donForm.orderId)}/sua-giao-hang`, {
        method: "POST",
        body: JSON.stringify({
          expected_revision: Number(donForm.expectedRevision),
          receiver_info: {
            receiver_name: ten,
            receiver_phone: sdt,
            shipping_address: dc,
            shipping_note: donForm.ghiChu.trim() || null,
          },
          amend_reason: donForm.amendReason.trim(),
          idempotency_key: donForm.idempotencyKey,
        }),
      });
    } else if (kieuLuu === "sua_san_pham") {
      kq = await api(`/don-hang-thuong-mai/${encodeURIComponent(donForm.orderId)}/sua-san-pham`, {
        method: "POST",
        body: JSON.stringify({
          expected_revision: Number(donForm.expectedRevision),
          quote_token: donForm.quote.quote_token,
          amend_reason: donForm.amendReason.trim(),
          receiver_info: {
            receiver_name: ten,
            receiver_phone: sdt,
            shipping_address: dc,
            shipping_note: donForm.ghiChu.trim() || null,
          },
          idempotency_key: donForm.idempotencyKey,
        }),
      });
    }

    dhXoaLenhTreo();

    if (donForm.cheDo === "edit") {
      const oid = donForm.orderId;
      toast(`Đã cập nhật đơn hàng ${donForm.maDon}.`);
      dhState.cheDoSua = false;
      _donDatLaiState();
      await Promise.all([
        loadOrders({ imLang: true }),
        dhTaiChiTiet(oid, true, { lichSu: "none" }),
      ]);
      if (typeof loadKho === "function" && khoState?.daTaiBoChon) loadKho({ imLang: true });
      return;
    }

    // Chế độ tạo mới thành công
    const convGoc = donForm.conversationId;
    const maMoi = kq?.ma_don || "";
    const oidMoi = kq?.order_id || "";
    toast(`Đã xác nhận đơn hàng ${maMoi}.`);

    if (convGoc) {
      const tongVuaTao = Number(kq?.payable_total_vnd || donForm.quote?.quote?.payable_total_vnd || 0);
      state.donHT = state.donHT || {};
      state.donHT[convGoc] = {
        ...(state.donHT[convGoc] || {}),
        daTai: false,
        vuaTao: {
          id: oidMoi,
          ma_don: maMoi,
          trang_thai: "da_chot",
          tong_tien: tongVuaTao,
          payable_total_vnd: tongVuaTao,
          created_at: new Date().toISOString(),
        },
      };
      if (typeof taiDonHoiThoai === "function") taiDonHoiThoai(convGoc, true);
    }

    await loadOrders({ imLang: true });
    if (typeof loadKho === "function" && khoState?.daTaiBoChon) loadKho({ imLang: true });
    window.donTaoDongNgay(true);
    if (state.view === "donhang" && oidMoi && coQuyen("don.doc")) {
      await dhTaiChiTiet(oidMoi, true);
    }
  } catch (err) {
    const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { maLoi: "", thongDiep: err?.message || "Lỗi xác nhận đơn hàng", indeterminate: false, rolledBack: true };
    if (pt.indeterminate || (err && err.ma === 504)) {
      toast("Giao dịch chưa rõ kết quả do hết thời gian chờ đồng bộ. Đã chuyển sang chế độ đối soát an toàn.", true);
      if (donForm.cheDo === "edit") {
        const oid = donForm.orderId;
        dhState.cheDoSua = false;
        _donDatLaiState();
        await Promise.all([loadOrders({ imLang: true }), dhTaiChiTiet(oid, false, { lichSu: "none" })]);
      } else {
        window.donTaoDongNgay(true);
        await loadOrders({ imLang: true });
      }
      return;
    }

    if (daLuuTreo) dhXoaLenhTreo();
    donForm.idempotencyKey = "";
    donForm.vanTayLenh = "";

    if (["QUOTE_EXPIRED", "QUOTE_SUPERSEDED", "PRICE_OR_PROMO_CHANGED"].includes(pt.maLoi)) {
      _donHuyHieuLucQuote(false);
    }
    donForm.loi = pt.thongDiep;
    _donVeGiaoDienHienHanh();
  } finally {
    donForm.dangGui = false;
  }
}

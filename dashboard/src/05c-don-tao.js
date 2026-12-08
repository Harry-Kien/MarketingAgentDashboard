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

function _boDauTiengViet(s) {
  return String(s || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D")
    .toLowerCase();
}

const donForm = {
  mo: false,
  cheDo: "create", // create | edit
  khoaNguCanh: false,
  orderId: "",
  maDon: "",
  expectedRevision: 0,
  contactId: "",
  contactInfo: null, // { id, display_name, phone, address, conversations[] }
  conversationId: "",
  conversationInfo: null, // { id, channel, nen_tang, customer_name }
  dsKhachTim: [],
  dsConvTim: [],
  dangTimNguCanh: false,
  khachTen: "",
  khachSdt: "",
  khachDiaChi: "",
  ghiChu: "",
  amendReason: "",
  voucherCode: "",
  shippingFeeVnd: 0,
  shippingDiscountVnd: 0,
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
  canChuyenChoDuyet: false,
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
  donForm.dsConvTim = [];
  donForm.phienDiaChi = (donForm.phienDiaChi || 0) + 1;
  donForm.nguoiNhanDaSua = false;
  donForm.diaChiDaChon = "";
  donForm.loiDiaChi = "";
  donForm.khachTen = "";
  donForm.khachSdt = "";
  donForm.khachDiaChi = "";
  donForm.ghiChu = "";
  donForm.amendReason = "";
  donForm.voucherCode = "";
  donForm.shippingFeeVnd = 0;
  donForm.shippingDiscountVnd = 0;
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
  donForm.canChuyenChoDuyet = false;
  donForm.banGocSua = null;
}

function _donHuyHieuLucQuote(danhDau = true) {
  const tungCo = Boolean(donForm.quote);
  donForm.quote = null;
  donForm.quoteDaXacNhan = false;
  donForm.idempotencyKey = "";
  donForm.vanTayLenh = "";
  donForm.canChuyenChoDuyet = false;
  if (tungCo && danhDau) {
    donForm.quoteBiHuyDoSua = true;
  }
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
  } catch (e) {
    donForm.loi = e.message || "Không tải được danh sách sản phẩm từ kho ERPNext.";
  } finally {
    donForm.dangTaiSp = false;
    _donVeGiaoDienHienHanh();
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
    if (dienNguoiNhan && donForm.cheDo === "create" && !donForm.nguoiNhanDaSua) {
      const macDinh = donForm.contactInfo.addresses.find(a => a.is_default);
      if (macDinh) _donDienDiaChi(macDinh.id);
      else {
        if (!donForm.khachTen && ct.display_name) donForm.khachTen = String(ct.display_name);
        if (!donForm.khachSdt && donForm.contactInfo.phone) donForm.khachSdt = donForm.contactInfo.phone;
        if (!donForm.khachDiaChi && dc) donForm.khachDiaChi = dc;
      }
    }
    if (!donForm.conversationId && convs.length === 1 && donForm.cheDo === "create") {
      donForm.conversationId = String(convs[0].id); donForm.conversationInfo = convs[0];
    }
    _donVeGiaoDienHienHanh();
  } catch(e) {
    if (donForm.contactId !== contactId || phien !== donForm.phienDiaChi) return;
    donForm.loiDiaChi = e.message;
    _donVeGiaoDienHienHanh();
  }
}
function _donDienDiaChi(id) {
  const a = donForm.contactInfo?.addresses?.find(x => x.id === id);
  donForm.diaChiDaChon = a ? a.id : "";
  if (!a) return;
  donForm.khachTen = a.receiver_name;
  donForm.khachSdt = a.receiver_phone;
  donForm.khachDiaChi = a.full_address;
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
      _donTaiChiTietKhach(donForm.contactId, !donForm.khachTen);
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

async function _donTimNguCanhKhachVaHoiThoai(tuKhoa = "") {
  donForm.dangTimNguCanh = true;
  const q = String(tuKhoa || "").trim();
  try {
    const tacVu = [];
    if (coQuyen("khach.doc")) {
      tacVu.push(
        api(`/contacts?limit=25&q=${encodeURIComponent(q)}`)
          .then((ds) => { donForm.dsKhachTim = Array.isArray(ds) ? ds : []; })
          .catch(() => { donForm.dsKhachTim = []; }),
      );
    }
    if (coQuyen("hoi_thoai.doc")) {
      const qs = q.length >= 2 ? `&q=${encodeURIComponent(q)}` : "";
      tacVu.push(
        api(`/inbox/conversations?loai=rieng&limit=25${qs}`)
          .then((r) => {
            donForm.dsConvTim = (r?.items || []).filter((cv) => htHopLeTaoDon(cv));
          })
          .catch(() => { donForm.dsConvTim = []; }),
      );
    }
    await Promise.all(tacVu);
  } finally {
    donForm.dangTimNguCanh = false;
    _donVeGiaoDienHienHanh();
  }
}

function _donLocGoiYSp(tuKhoa) {
  const tk = _boDauTiengViet(tuKhoa || "").trim();
  const ds = donForm.danhMucSp || [];
  const kq = !tk
    ? ds.slice(0, 20)
    : ds.filter((sp) => _boDauTiengViet(`${sp.item_code} ${sp.item_name}`).includes(tk)).slice(0, 25);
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
  _donHuyHieuLucQuote(true);
  _donVeGiaoDienHienHanh();
}

/* ---------------- Tính báo giá sống & Thực thi Lưu đơn ---------------- */

function _donKiemTraHopLePhiShip() {
  const fee = Number(donForm.shippingFeeVnd);
  const disc = Number(donForm.shippingDiscountVnd);
  if (!Number.isInteger(fee) || fee < 0) return "Phí vận chuyển phải là số nguyên không âm (VND).";
  if (!Number.isInteger(disc) || disc < 0) return "Giảm phí vận chuyển phải là số nguyên không âm (VND).";
  if (disc > fee) return "Giảm phí vận chuyển không được lớn hơn phí vận chuyển.";
  return "";
}

async function _donTinhBaoGia() {
  if (donForm.dangTinhQuote || donForm.dangGui) return;
  donForm.loi = "";
  donForm.canChuyenChoDuyet = false;

  if (donForm.cheDo === "create" && !donForm.contactId && !donForm.conversationId) {
    donForm.loi = "Vui lòng chọn khách hàng hiện có hoặc hội thoại hợp lệ trước khi tính báo giá.";
    _donVeGiaoDienHienHanh();
    return;
  }
  if (!donForm.items.length) {
    donForm.loi = "Vui lòng thêm ít nhất 1 sản phẩm vào đơn hàng.";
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
    const body = {
      items: donForm.items.map((x) => ({ item_code: x.item_code, qty: Number(x.qty) })),
      voucher_code: donForm.voucherCode.trim() || null,
      shipping_fee_vnd: Number(donForm.shippingFeeVnd || 0),
      shipping_discount_vnd: Number(donForm.shippingDiscountVnd || 0),
    };
    if (donForm.cheDo === "edit") {
      body.target_order_id = donForm.orderId;
    } else {
      if (donForm.conversationId) body.conversation_id = donForm.conversationId;
      if (donForm.contactId) body.contact_id = donForm.contactId;
    }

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
    toast("Đã tính báo giá sống từ ERPNext (chưa giữ hàng).");
  } catch (err) {
    const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { thongDiep: err?.message || "Lỗi tính báo giá" };
    donForm.loi = pt.thongDiep;
  } finally {
    donForm.dangTinhQuote = false;
    _donVeGiaoDienHienHanh();
  }
}

async function _donDamBaoXacNhanBaoGia() {
  if (!donForm.quote || !donForm.quote.quote_token) {
    throw new Error("Vui lòng bấm Tính báo giá trước khi lưu đơn hàng.");
  }
  if (donForm.quoteDaXacNhan) return;

  const payload = {};
  if (donForm.conversationId) payload.conversation_id = donForm.conversationId;
  if (donForm.loaiXacNhan === "message") {
    if (!donForm.tinNhanXacNhanId) {
      throw new Error("Vui lòng chọn tin nhắn xác nhận của khách hàng (gửi sau thời điểm tạo báo giá) hoặc chuyển sang Ghi chú xác nhận thủ công.");
    }
    payload.confirmation_message_id = donForm.tinNhanXacNhanId;
  } else {
    const note = String(donForm.ghiChuXacNhan || "").trim();
    if (note.length < 5) {
      throw new Error("Vui lòng nhập ghi chú xác nhận báo giá của khách tối thiểu 5 ký tự.");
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
  // kieuLuu: 'cho_duyet' | 'truc_tiep' | 'sua_giao_hang' | 'sua_san_pham'
  if (donForm.dangGui || donForm.dangTinhQuote) return;
  donForm.loi = "";
  donForm.canChuyenChoDuyet = false;

  const ten = String(donForm.khachTen || "").trim();
  const sdt = String(donForm.khachSdt || "").trim();
  const dc = String(donForm.khachDiaChi || "").trim();
  if (!ten || !sdt || !dc) {
    donForm.loi = "Vui lòng nhập đầy đủ họ tên, số điện thoại và địa chỉ người nhận.";
    _donVeGiaoDienHienHanh();
    return;
  }

  if (donForm.cheDo === "edit") {
    if (String(donForm.amendReason || "").trim().length < 3) {
      donForm.loi = "Bắt buộc nhập lý do chỉnh sửa đơn tối thiểu 3 ký tự.";
      _donVeGiaoDienHienHanh();
      return;
    }
  }

  const canQuote = kieuLuu !== "sua_giao_hang";
  if (canQuote && (!donForm.quote || !donForm.quote.quote_token)) {
    donForm.loi = donForm.quoteBiHuyDoSua
      ? "Dữ liệu sản phẩm / voucher / phí vận chuyển đã thay đổi làm báo giá cũ hết hiệu lực. Vui lòng bấm Tính báo giá lại."
      : "Vui lòng bấm Tính báo giá trước khi lưu đơn.";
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
      idempotency_key: kieuLuu === "cho_duyet" ? "" : donForm.idempotencyKey,
      quote_token: donForm.quote?.quote_token || "",
      order_id: donForm.orderId || "",
      ma_don: donForm.maDon || "",
      command_type: cmdType,
      la_tao_truc_tiep: kieuLuu === "truc_tiep",
    });
    daLuuTreo = true;

    let kq = null;
    if (kieuLuu === "cho_duyet") {
      kq = await api("/don-hang-thuong-mai/yeu-cau-cho-duyet", {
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
    } else if (kieuLuu === "truc_tiep") {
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
    toast(
      kieuLuu === "cho_duyet"
        ? `Đã tạo yêu cầu chờ duyệt ${maMoi} (chưa giữ hàng).`
        : `Đã xác nhận đơn hàng ${maMoi}${kq?.erp_ma_don ? ` · ${kq.erp_ma_don}` : ""} (đã giữ 100% tồn).`,
    );

    if (convGoc) {
      const tongVuaTao = Number(kq?.payable_total_vnd || donForm.quote?.quote?.payable_total_vnd || 0);
      state.donHT = state.donHT || {};
      state.donHT[convGoc] = {
        ...(state.donHT[convGoc] || {}),
        daTai: false,
        vuaTao: {
          id: oidMoi,
          ma_don: maMoi,
          trang_thai: kieuLuu === "cho_duyet" ? "cho_duyet" : "da_chot",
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
    const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { maLoi: "", thongDiep: err?.message || "Lỗi lưu đơn", indeterminate: false, rolledBack: true };
    if (pt.indeterminate || (err && err.ma === 504)) {
      toast("Giao dịch chưa rõ kết quả do hết thời gian chờ ERPNext. Đã chuyển sang chế độ đối soát an toàn.", true);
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

    if (pt.maLoi === "PENDING_ORDER_APPROVAL_REQUIRED") {
      donForm.canChuyenChoDuyet = true;
    } else if (["QUOTE_EXPIRED", "QUOTE_SUPERSEDED", "PRICE_OR_PROMO_CHANGED"].includes(pt.maLoi)) {
      _donHuyHieuLucQuote(false);
    }
    donForm.loi = pt.thongDiep;
    _donVeGiaoDienHienHanh();
  } finally {
    donForm.dangGui = false;
  }
}

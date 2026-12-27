/* ---------------- WP-CM-08 GĐ3: Quản trị Đơn hàng thương mại B1-Lean (Mục 3.1 & Mục 4) ---------------- */

/* Dấu nhận biết gói: thư mục này chỉ được nối vào `app-erpnext.js`
   (dashboard/nguon-erpnext.json). Mã dùng chung hỏi qua `dangChayGoiErpnext()`
   ở nen/01-nen.js. Là KHAI BÁO HÀM chứ không phải hằng: khai báo hàm được
   nâng lên đầu cả tệp đã nối, nên tệp đứng trước hỏi lúc nào cũng an toàn;
   `const` thì ném ReferenceError nếu bị hỏi trước dòng này. */
function laGoiThuongMaiErpnext() { return true; }

/* Bảo toàn hằng nhãn dùng chung với Hội thoại (19-trach-nhiem.js) và test canh TRANG_THAI_DON */
const ORDER_LABEL = {
  cho_duyet: "Chờ duyệt", da_chot: "Đã chốt", da_huy: "Đã huỷ",
  cho_dong_bo: "Chờ đồng bộ kho", da_giao: "Đã giao",
};
const ORDER_TONE = {
  cho_duyet: "duyet", da_chot: "chot", da_huy: "huy",
  cho_dong_bo: "duyet", da_giao: "chot",
};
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
  sending: "Đang gửi hãng",
  confirmed: "Đã xác nhận",
  rejected: "Hãng từ chối",
  unknown_timeout: "Chờ đối soát vận đơn",
  reconciling: "Đang đối soát vận đơn",
  reconciled: "Đã đối soát",
  manual_required: "Cần xác nhận vận đơn thủ công",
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
const vnd = (n) => Number(n || 0).toLocaleString("vi-VN") + "đ";
const HIEN_VIETQR = false;
let VAN_CHUYEN = null;

/* Từ điển chuẩn 8 trục trạng thái độc lập của đơn hàng thương mại B1-Lean (0074) */
const DH_TRUC_META = {
  phe_duyet: {
    ten: "Phê duyệt",
    gia_tri: {
      khong_can: ["Không cần duyệt", "plain"],
      cho_duyet: ["Chờ duyệt", "duyet"],
      da_duyet: ["Đã duyệt", "chot"],
      tu_choi: ["Từ chối", "huy"],
    },
  },
  thuong_mai: {
    ten: "Đơn thương mại",
    gia_tri: {
      nhap: ["Nháp", "plain"],
      yeu_cau_dat_hang: ["Yêu cầu chờ duyệt", "duyet"],
      dang_xac_nhan: ["Đang xác nhận", "duyet"],
      da_xac_nhan: ["Đã xác nhận", "chot"],
      dang_sua: ["Đang chỉnh sửa", "duyet"],
      dang_huy: ["Đang hủy", "duyet"],
      da_ban_giao: ["Đã bàn giao", "chot"],
      hoan_tat: ["Hoàn tất", "chot"],
      da_huy: ["Đã hủy", "huy"],
      tu_choi_nghiep_vu: ["Từ chối nghiệp vụ", "huy"],
    },
  },
  giu_hang: {
    ten: "Giữ hàng ERP",
    gia_tri: {
      chua_giu: ["Chưa giữ hàng", "plain"],
      da_giu_du: ["Đã giữ 100% (SRE)", "chot"],
      cho_xuat_kho_ban_giao: ["Chờ xuất kho bàn giao", "duyet"],
      da_xuat_kho: ["Đã xuất kho", "chot"],
      da_giai_phong: ["Đã giải phóng giữ hàng", "plain"],
    },
  },
  van_chuyen: {
    ten: "Vận chuyển",
    gia_tri: {
      chua_tao_van_don: ["Chưa tạo vận đơn", "plain"],
      cho_doi_soat_van_don: ["Chờ đối soát vận đơn", "duyet"],
      cho_lay_hang: ["Chờ lấy hàng", "duyet"],
      da_ban_giao_hang: ["Đã bàn giao hãng", "chot"],
      dang_giao: ["Đang giao", "duyet"],
      giao_thanh_cong: ["Giao thành công", "chot"],
      giao_that_bai: ["Giao thất bại", "huy"],
      dang_hoan: ["Đang hoàn hàng", "duyet"],
      da_hoan: ["Đã hoàn về", "huy"],
      da_huy_van_don: ["Đã hủy vận đơn", "plain"],
    },
  },
  thanh_toan: {
    ten: "Thanh toán",
    gia_tri: {
      chua_thanh_toan: ["Chưa thanh toán", "plain"],
      thanh_toan_mot_phan: ["Thanh toán một phần", "duyet"],
      da_thanh_toan: ["Đã thanh toán", "chot"],
    },
  },
  doi_tra: {
    ten: "Đổi trả",
    gia_tri: {
      khong_co: ["Không phát sinh", "plain"],
      yeu_cau_doi_tra: ["Yêu cầu đổi trả", "duyet"],
      da_duyet_doi_tra: ["Đã duyệt đổi trả", "duyet"],
      da_kiem_hang_hoan: ["Đã kiểm hàng hoàn", "duyet"],
      da_nhap_kho_hoan: ["Đã nhập kho hoàn", "chot"],
      tu_choi_doi_tra: ["Từ chối đổi trả", "huy"],
    },
  },
  hoan_tien: {
    ten: "Hoàn tiền",
    gia_tri: {
      khong_can: ["Không cần hoàn", "plain"],
      can_hoan_tien: ["Cần hoàn tiền", "huy"],
      hoan_mot_phan: ["Hoàn một phần", "duyet"],
      da_hoan_tien: ["Đã hoàn tiền", "chot"],
    },
  },
  dong_bo: {
    ten: "Đồng bộ ERP",
    gia_tri: {
      chua_dong_bo: ["Chưa đồng bộ", "plain"],
      dang_xu_ly: ["Đang đồng bộ", "duyet"],
      da_dong_bo: ["Đã đồng bộ", "chot"],
      chua_ro_ket_qua: ["Chưa rõ kết quả", "huy"],
      cho_doi_soat: ["Chờ đối soát lệnh", "huy"],
      loi_nghiep_vu: ["Lỗi nghiệp vụ", "huy"],
      can_xu_ly_thu_cong: ["Cần xử lý thủ công", "huy"],
    },
  },
};

const DH_DOI_SOAT_COD_LABEL = {
  khong_ap_dung: "Không áp dụng COD",
  chua_thu_ho: "Chưa thu hộ COD",
  cho_thu_ho: "Chờ thu hộ / chưa xác nhận COD",
  hang_bao_da_thu_cho_doi_soat: "Hãng báo đã thu (chờ đối soát tiền thực nhận)",
  da_doi_soat: "Đã đối soát quyết toán COD",
  lech_doi_soat: "Lệch đối soát COD",
};

const DH_PT_THANH_TOAN_LABEL = {
  bank_transfer: "Chuyển khoản ngân hàng",
  vietqr: "Chuyển khoản VietQR",
  cash: "Tiền mặt",
  cod_manual: "Thu hộ COD (đối soát thủ công)",
  other: "Phương thức khác",
};

const DH_SS_LENH_TREO = "cskh_don_lenh_treo";

const dhState = {
  q: "",
  kpiNhanh: "all", // all | cho_duyet | da_chot | can_xu_ly
  boLoc: {
    kenh: [],
    phe_duyet: [],
    thuong_mai: [],
    giu_hang: [],
    van_chuyen: [],
    thanh_toan: [],
    doi_tra: [],
    hoan_tien: [],
    dong_bo: [],
  },
  tu_ngay: "",
  den_ngay: "",
  page: 1,
  pageSize: 20,
  total: 0,
  kpis: null,
  availableChannels: ["webchat", "zalo_personal", "zalo_oa", "facebook", "instagram", "whatsapp"],
  items: [],
  dangTai: false,
  loiTai: null,
  menuMoId: "",
  openId: null,
  detail: null,
  detailFingerprint: "",
  renderedOrderId: null,
  renderedTab: null,
  shipAccOpenOrderId: null,
  erpAccOpenOrderId: null,
  techAccOpenOrderId: null,
  tab: "tong_quan",
  cheDoSua: false,
  quayVe: null,
  searchTimer: null,
  listRequest: 0,
  detailRequest: 0,
  daGanSuKien: false,
  lenhTreo: null,
  dangDoiSoatLenh: false,
};

let dhPopLocCtrl = null;

function dhFullTime(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString("vi-VN", {
      timeZone: "Asia/Ho_Chi_Minh",
      day: "2-digit", month: "2-digit", year: "numeric",
      hour: "2-digit", minute: "2-digit",
    });
  } catch {
    return String(iso);
  }
}

function dhCapFirst(s) {
  const t = String(s || "");
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : "";
}

function dhNhanTruc(truc, ma) {
  const m = DH_TRUC_META[truc]?.gia_tri?.[ma];
  return m ? m[0] : (ma || "—");
}

function dhTheTruc(truc, ma, phuClass = "") {
  const m = DH_TRUC_META[truc]?.gia_tri?.[ma];
  const nhan = m ? m[0] : (ma || "—");
  const tone = m ? m[1] : "plain";
  return `<span class="tag tag--${esc(tone)}${phuClass ? " " + esc(phuClass) : ""}">${esc(nhan)}</span>`;
}

function dhSinhIdempotencyKey(prefix = "don") {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
}

/* ---------------- Bộ lọc đa tiêu chí Accordion 8 trục + Kênh + Ngày (Mục 3.1) ---------------- */

function dhTenKenhChuan(maKenh) {
  const k = String(maKenh || "").trim();
  if (!k) return "Chưa xác định";
  if (typeof tenKenhTiepNhan === "function") return tenKenhTiepNhan(k);
  const bang = {
    webchat: "Web chat",
    zalo_personal: "Zalo",
    zalo_oa: "Zalo OA",
    facebook: "Facebook",
    instagram: "Instagram",
    whatsapp: "WhatsApp",
    khong_ro: "Chưa xác định",
  };
  return bang[k] || k;
}

function dhXayNhomBoLoc() {
  const dsKenh = (dhState.availableChannels || [])
    .filter((k) => k && k !== "zalocrm" && k !== "chatwoot" && k !== "phong_thu");
  const kenhHopNhat = [...new Set(["webchat", "zalo_personal", "zalo_oa", "facebook", "instagram", "whatsapp", ...dsKenh])];
  const nhom = [
    {
      key: "kenh",
      label: "Kênh tiếp nhận",
      options: kenhHopNhat.map((k) => ({ value: k, label: dhTenKenhChuan(k) })),
    },
  ];
  for (const truc of ["phe_duyet", "thuong_mai", "giu_hang", "van_chuyen", "thanh_toan", "doi_tra", "hoan_tien", "dong_bo"]) {
    const meta = DH_TRUC_META[truc];
    nhom.push({
      key: truc,
      label: meta.ten,
      options: Object.entries(meta.gia_tri).map(([val, [nhan]]) => ({ value: val, label: nhan })),
    });
  }
  return nhom;
}

function dhDamBaoPopoverLoc() {
  if (dhPopLocCtrl || typeof window.spTaoFilterPopover !== "function") return dhPopLocCtrl;
  const nut = $("#dhNutLoc");
  const khung = $("#dhPopLoc");
  const dem = $("#dhDemLoc");
  if (!nut || !khung) return null;

  dhPopLocCtrl = window.spTaoFilterPopover({
    nutEl: nut,
    popEl: khung,
    demEl: dem,
    accordion: true,
    layNhom: () => dhXayNhomBoLoc(),
    layGiaTri: () => dhState.boLoc,
    onApply: (giaTriMoi) => {
      dhState.boLoc = {
        kenh: giaTriMoi.kenh || [],
        phe_duyet: giaTriMoi.phe_duyet || [],
        thuong_mai: giaTriMoi.thuong_mai || [],
        giu_hang: giaTriMoi.giu_hang || [],
        van_chuyen: giaTriMoi.van_chuyen || [],
        thanh_toan: giaTriMoi.thanh_toan || [],
        doi_tra: giaTriMoi.doi_tra || [],
        hoan_tien: giaTriMoi.hoan_tien || [],
        dong_bo: giaTriMoi.dong_bo || [],
      };
      dhState.kpiNhanh = "all";
      dhState.page = 1;
      loadOrders();
    },
  });
  return dhPopLocCtrl;
}

function dhCoLoc() {
  if ((dhState.q || "").trim()) return true;
  if (dhState.kpiNhanh && dhState.kpiNhanh !== "all") return true;
  if (dhState.tu_ngay || dhState.den_ngay) return true;
  return Object.values(dhState.boLoc || {}).some((ds) => Array.isArray(ds) && ds.length > 0);
}

function dhDatLaiBoLoc() {
  dhState.q = "";
  dhState.kpiNhanh = "all";
  dhState.tu_ngay = "";
  dhState.den_ngay = "";
  dhState.boLoc = {
    kenh: [],
    phe_duyet: [],
    thuong_mai: [],
    giu_hang: [],
    van_chuyen: [],
    thanh_toan: [],
    doi_tra: [],
    hoan_tien: [],
    dong_bo: [],
  };
  dhState.page = 1;
  const oTim = $("#orderSearch");
  if (oTim) oTim.value = "";
  const oTu = $("#orderFrom");
  if (oTu) oTu.value = "";
  const oDen = $("#orderTo");
  if (oDen) oDen.value = "";
  dhDamBaoPopoverLoc()?.capNhatHuyHieu(dhState.boLoc);
  loadOrders();
}

function dhCapNhatQuyenToolbar() {
  const nutTao = $("#dhNutTaoDon");
  if (!nutTao) return;
  // Đúng requirement DH-04: chỉ tài khoản có quyền tạo đơn mới (`don.tao`) và đọc tồn kho (`kho.doc`) mới được mở form tạo đơn
  const coQuyenTao = coQuyen("don.tao") && coQuyen("kho.doc");
  nutTao.hidden = !coQuyenTao;
}

function dhCapNhatChieuCaoToolbar() {
  const tb = $("#orderToolbar");
  const panel = tb?.closest(".dh-khung");
  if (tb && panel) panel.style.setProperty("--dh-toolbar-h", tb.offsetHeight + "px");
}

/* ---------------- 4 Thẻ thống kê KPI & Bảng 9 cột Đơn hàng (Mục 3.1) ---------------- */

function dhGioNgan(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleTimeString("vi-VN", {
      timeZone: "Asia/Ho_Chi_Minh",
      hour: "2-digit", minute: "2-digit",
    });
  } catch {
    return "—";
  }
}

function dhNgayNgan(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleDateString("vi-VN", {
      timeZone: "Asia/Ho_Chi_Minh",
      day: "2-digit", month: "2-digit", year: "numeric",
    });
  } catch {
    return "";
  }
}

function dhVeKpi(kpis) {
  const box = $("#orderKpi");
  if (!box) return;
  if (!kpis) {
    box.innerHTML = [
      ["Tổng đơn", "—", "Đang tải dữ liệu đơn hàng"],
      ["Đã xác nhận", "—", "Đơn đã xác nhận đang xử lý"],
      ["Đã giao hàng", "—", "Đã giao thành công tới khách"],
      ["Cần xử lý", "—", "Đối soát · hoàn tiền · giao lỗi"],
    ].map(([nhan, val, phu]) => `
      <div class="readout__cell readout__cell--tinh">
        <span class="readout__label">${esc(nhan)}</span>
        <span class="readout__value">${esc(val)}</span>
        <span class="readout__unit">${esc(phu)}</span>
      </div>`).join("");
    return;
  }

  const phuCanXuLy = kpis.cho_doi_soat_lenh > 0
    ? `${num(kpis.cho_doi_soat_lenh)} đơn chờ đối soát`
    : (kpis.cho_duyet > 0 ? `${num(kpis.cho_duyet)} đơn chờ duyệt cũ` : "cần nhân viên kiểm tra");

  const the = [
    ["all", "Tổng đơn", num(kpis.tong_don), "trong phạm vi kênh được phân quyền", false],
    ["da_chot", "Đã xác nhận", num(kpis.da_chot), "đơn đã xác nhận đang xử lý", false],
    ["da_giao", "Đã giao hàng", num(kpis.da_giao), "đã giao thành công tới khách", false],
    ["can_xu_ly", "Cần xử lý", num(kpis.can_xu_ly), phuCanXuLy, Number(kpis.can_xu_ly) > 0],
  ];

  box.innerHTML = the.map(([ma, nhan, val, phu, canhBao]) => {
    const dangChon = dhState.kpiNhanh === ma;
    return `
      <button type="button" class="readout__cell${dangChon ? " is-on" : ""}${canhBao ? " dh-kpi--warn" : ""}" data-dh-kpi="${esc(ma)}" aria-pressed="${dangChon}">
        <span class="readout__label">${esc(nhan)}</span>
        <span class="readout__value">${esc(val)}</span>
        <span class="readout__unit">${esc(phu)}</span>
      </button>`;
  }).join("");
}

function dhVeTrangThaiTongHop(o) {
  const ax = o.axes || {};
  const the = [];
  let rowCls = "";

  if (o.has_pending_command || ["chua_ro_ket_qua", "cho_doi_soat", "can_xu_ly_thu_cong", "loi_nghiep_vu"].includes(ax.dong_bo)) {
    the.push(dhTheTruc("dong_bo", ax.dong_bo || "cho_doi_soat"));
    rowCls = "is-alert";
  } else if (ax.phe_duyet === "cho_duyet") {
    the.push('<span class="tag tag--duyet">Chờ duyệt</span>');
    rowCls = "is-warn";
  } else if (ax.thuong_mai === "da_huy") {
    the.push('<span class="tag tag--huy">Đã hủy</span>');
  } else {
    the.push(dhTheTruc("thuong_mai", ax.thuong_mai || "da_xac_nhan"));
    if (ax.giu_hang === "cho_xuat_kho_ban_giao") {
      rowCls = rowCls || "is-warn";
    }
  }

  if (ax.hoan_tien === "can_hoan_tien") {
    the.push('<span class="tag tag--huy">Cần hoàn tiền</span>');
    rowCls = "is-alert";
  } else if (ax.doi_tra && ax.doi_tra !== "khong_co") {
    the.push(dhTheTruc("doi_tra", ax.doi_tra));
    rowCls = rowCls || "is-warn";
  }

  if (o.yeu_cau_huy_luc && ax.thuong_mai !== "da_huy" && o.trang_thai_legacy !== "da_huy" && o.trang_thai_legacy !== "da_giao") {
    the.push('<span class="tag tag--duyet">Khách xin huỷ</span>');
    rowCls = rowCls || "is-warn";
  }

  return { html: `<div class="kho-tt-stack">${the.join("")}</div>`, rowCls };
}

function dhVeOThanhToan(o) {
  const ax = o.axes || {};
  const fin = o.financial || {};
  const daThu = Number(fin.actual_received_vnd || 0);
  const conLai = Number(fin.remaining_payable_vnd || 0);
  const the = [dhTheTruc("thanh_toan", ax.thanh_toan || "chua_thanh_toan")];
  if (daThu > 0 && conLai > 0) {
    the.push(`<span class="dh-sub">Còn ${esc(vnd0(conLai))}</span>`);
  } else if (daThu === 0 && fin.trang_thai_doi_soat_cod === "hang_bao_da_thu_cho_doi_soat") {
    the.push('<span class="dh-sub">COD chờ đối soát</span>');
  }
  return `<div class="kho-tt-stack">${the.join("")}</div>`;
}

function dhVeOVanChuyen(o) {
  const ax = o.axes || {};
  const sh = o.shipping || {};
  const wbSt = sh.waybill_request_status || "not_sent";
  if (!sh.ma_van_don && VAN_DON_DOI_SOAT_CHAN.has(wbSt)) {
    return `<div class="kho-tt-stack"><span class="tag tag--duyet">${esc(VAN_DON_YEU_CAU_LABEL[wbSt] || wbSt)}</span></div>`;
  }
  const the = [dhTheTruc("van_chuyen", ax.van_chuyen || "chua_tao_van_don")];
  if (sh.ma_van_don) {
    const hangTxt = sh.don_vi_van_chuyen ? `${String(sh.don_vi_van_chuyen).toUpperCase()} · ` : "";
    the.push(`<span class="dh-sub dh-sub--ma-vd mono" title="${esc(hangTxt + sh.ma_van_don)}">${esc(sh.ma_van_don)}</span>`);
  }
  return `<div class="kho-tt-stack">${the.join("")}</div>`;
}

function dhDongMenuBaCham() {
  dhState.menuMoId = "";
  $$("#orders .kho-menu-pop").forEach((el) => { el.hidden = true; });
  $$("#orders [data-dh-menu]").forEach((btn) => btn.setAttribute("aria-expanded", "false"));
}

function dhDanhSachHanhDongPhu(o) {
  const act = o.allowed_actions || {};
  const ds = [];
  if (act.can_approve && coQuyen("don.duyet")) {
    ds.push({ attr: `data-dh-duyet="${esc(o.id)}"`, nhan: "Phê duyệt & giữ hàng", nguy: false });
  }
  if (act.can_record_payment && coQuyen("don.sua")) {
    ds.push({ attr: `data-dh-thu-tien="${esc(o.id)}"`, nhan: "Ghi nhận thanh toán", nguy: false });
  }
  if (act.can_handoff_stock_out && coQuyen("van_chuyen.ban_giao")) {
    ds.push({ attr: `data-dh-ban-giao="${esc(o.id)}"`, nhan: "Xuất kho bàn giao", nguy: false });
  }
  if (act.can_reconcile_command && (coQuyen("don.duyet") || coQuyen("don.sua") || coQuyen("don.tao") || coQuyen("van_chuyen.ban_giao"))) {
    ds.push({ attr: `data-dh-doi-soat="${esc(o.id)}"`, nhan: "Đối soát giao dịch", nguy: false });
  }
  // Nút Hủy đơn chỉ nằm trong menu phụ ⋯ (không đặt nút đỏ thường trực trên từng dòng)
  if (act.can_cancel && coQuyen("don.sua")) {
    ds.push({ attr: `data-dh-huy="${esc(o.id)}"`, nhan: "Hủy đơn hàng", nguy: true });
  }
  return ds;
}

function dhVeDanhSach() {
  dhCapNhatQuyenToolbar();
  const dsEl = $("#orders");
  const pagerEl = $("#orderPager");
  const resetBtn = $("#orderReset");
  if (resetBtn) resetBtn.hidden = !dhCoLoc();
  if (!dsEl) return;
  dsEl.setAttribute("aria-busy", dhState.dangTai ? "true" : "false");

  if (dhState.dangTai && !dhState.items.length && !dhState.loiTai) {
    dsEl.innerHTML = '<p class="empty" role="status">Đang tải danh sách đơn hàng…</p>';
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  if (dhState.loiTai) {
    dsEl.innerHTML = window.spVeKhungLoiERP
      ? window.spVeKhungLoiERP(dhState.loiTai, "data-dh-tai-lai")
      : `<div class="dh-empty"><p class="empty">${esc(dhState.loiTai.thongDiep || "Không tải được đơn hàng")}</p><button type="button" class="btn btn--sm" data-dh-tai-lai="1">Thử lại</button></div>`;
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  if (!dhState.items.length) {
    dsEl.innerHTML = dhCoLoc()
      ? `<div class="dh-empty"><p class="empty">Không có đơn hàng nào khớp điều kiện tìm kiếm hoặc bộ lọc hiện tại.</p><button type="button" class="btn btn--sm" data-dh-xoa-loc="1">Đặt lại bộ lọc</button></div>`
      : '<div class="dh-empty"><p class="empty">Chưa có đơn hàng nào trong phạm vi kênh được phân quyền.</p></div>';
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  const coSua = coQuyen("don.sua");
  const rowsHtml = dhState.items.map((o) => {
    const tt = dhVeTrangThaiTongHop(o);
    const rec = o.receiver || {};
    const c360 = o.customer_360 || null;
    const fin = o.financial || {};
    const act = o.allowed_actions || {};
    const khacNguoiNhan = c360 && c360.display_name && rec.receiver_name && c360.display_name.trim() !== rec.receiver_name.trim();
    const kenhHtml = typeof srcBadge === "function"
      ? srcBadge(o.channel, o.nen_tang)
      : `<span class="tag tag--plain">${esc(dhTenKenhChuan(o.nen_tang || o.channel))}</span>`;
    const dsPhu = dhDanhSachHanhDongPhu(o);
    const menuHtml = dsPhu.length ? `
      <div class="kho-menu-boc">
        <button type="button" class="btn btn--sm btn--ghost kho-menu-nut" data-dh-menu="${esc(o.id)}" aria-label="Thao tác khác cho đơn ${esc(o.ma_don)}" aria-expanded="false">⋯</button>
        <div class="kho-menu-pop" role="menu" hidden>
          ${dsPhu.map((m) => `<button type="button" class="kho-menu-muc${m.nguy ? " kho-menu-muc--canh-bao" : ""}" role="menuitem" ${m.attr}>${esc(m.nhan)}</button>`).join("")}
        </div>
      </div>` : "";

    const uuDaiSub = o.applied_voucher_code
      ? `<div class="dh-sub">Voucher: <code>${esc(o.applied_voucher_code)}</code></div>`
      : (Number(fin.promo_discount_vnd || 0) > 0 ? `<div class="dh-sub">Giảm KM: -${esc(vnd0(fin.promo_discount_vnd))}</div>` : "");

    return `
      <tr class="dh-tr ${tt.rowCls}${dhState.openId === o.id ? " is-on" : ""}" data-dh-row="${esc(o.id)}">
        <td class="dh-ma">
          <button type="button" class="nk-act-btn mono" data-dh-xem="${esc(o.id)}" title="${esc(o.ma_don)}">${esc(o.ma_don)}</button>
          <div class="dh-sub">${num(o.total_qty)} sản phẩm</div>
        </td>
        <td class="dh-khach-col">
          <div class="dh-khach">${esc(rec.receiver_name || c360?.display_name || "Khách hàng")}</div>
          <div class="dh-sub mono">${esc(rec.receiver_phone || c360?.primary_phone || "—")}</div>
        </td>
        <td>${kenhHtml}</td>
        <td>${tt.html}</td>
        <td>${dhVeOThanhToan(o)}</td>
        <td>${dhVeOVanChuyen(o)}</td>
        <td class="is-num dh-money">
          <b>${esc(vnd0(fin.payable_total_vnd))}</b>
          ${uuDaiSub}
        </td>
        <td class="dh-time">
          <div>${esc(dhGioNgan(o.created_at))}</div>
          <div class="dh-sub">${esc(dhNgayNgan(o.created_at))}</div>
        </td>
        <td class="is-act dh-act-col">
          <div class="kho-act-wrap dh-act-wrap">
            <button type="button" class="btn btn--sm btn--ghost dh-act-icon" data-dh-xem="${esc(o.id)}" title="Xem chi tiết" aria-label="Xem chi tiết đơn ${esc(o.ma_don)}">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z" />
                <circle cx="12" cy="12" r="3" />
              </svg>
            </button>
            ${act.can_amend && coSua ? `<button type="button" class="btn btn--sm" data-dh-sua="${esc(o.id)}">Sửa</button>` : ""}
            ${menuHtml}
          </div>
        </td>
      </tr>`;
  }).join("");

  const cardsHtml = dhState.items.map((o) => {
    const tt = dhVeTrangThaiTongHop(o);
    const rec = o.receiver || {};
    const fin = o.financial || {};
    const act = o.allowed_actions || {};
    const kenhHtml = typeof srcBadge === "function"
      ? srcBadge(o.channel, o.nen_tang)
      : `<span class="tag tag--plain">${esc(dhTenKenhChuan(o.nen_tang || o.channel))}</span>`;
    return `
      <article class="dh-card ${tt.rowCls}" data-dh-card="${esc(o.id)}">
        <div class="dh-card__top">
          <div>
            <b class="mono">${esc(o.ma_don)}</b>
            <div class="dh-sub">${num(o.total_qty)} sản phẩm</div>
          </div>
          ${tt.html}
        </div>
        <div class="dh-card__mid">
          <span><b>${esc(rec.receiver_name || "Khách hàng")}</b> · <span class="mono">${esc(rec.receiver_phone || "—")}</span></span>
          <b>${esc(vnd0(fin.payable_total_vnd))}</b>
        </div>
        <div class="dh-card__meta">
          ${kenhHtml}
          ${dhTheTruc("thanh_toan", o.axes?.thanh_toan || "chua_thanh_toan")}
          ${dhTheTruc("van_chuyen", o.axes?.van_chuyen || "chua_tao_van_don")}
          <span>${esc(dhFullTime(o.created_at))}</span>
        </div>
        <div class="dh-card__bot kho-card__bot">
          <button type="button" class="btn btn--sm btn--ghost" data-dh-xem="${esc(o.id)}">Xem chi tiết</button>
          ${act.can_amend && coSua ? `<button type="button" class="btn btn--sm" data-dh-sua="${esc(o.id)}">Sửa</button>` : ""}
          ${act.can_approve && coQuyen("don.duyet") ? `<button type="button" class="btn btn--sm btn--primary" data-dh-duyet="${esc(o.id)}">Phê duyệt</button>` : ""}
          ${act.can_record_payment && coSua ? `<button type="button" class="btn btn--sm" data-dh-thu-tien="${esc(o.id)}">Thanh toán</button>` : ""}
        </div>
      </article>`;
  }).join("");

  dsEl.innerHTML = `
    <div class="dh-table-wrap dh-orders-wrap">
      <table class="dh-table dh-orders-table">
        <thead>
          <tr>
            <th class="dh-col-ma">Mã đơn</th>
            <th class="dh-col-khach">Khách hàng</th>
            <th class="dh-col-kenh">Kênh</th>
            <th class="dh-col-tt">Trạng thái</th>
            <th class="dh-col-pay">Thanh toán</th>
            <th class="dh-col-vc">Vận chuyển</th>
            <th class="is-num dh-col-tong">Tổng tiền</th>
            <th class="dh-col-tg">Thời gian</th>
            <th class="is-act dh-act-col">Thao tác</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    <div class="dh-cards">${cardsHtml}</div>`;

  if (typeof window.spVePhanTrang === "function") {
    window.spVePhanTrang(pagerEl, {
      page: dhState.page,
      pageSize: dhState.pageSize,
      total: dhState.total,
      attr: "data-opage",
    });
  }
}

/* ---------------- Tải dữ liệu từ /api/don-hang-thuong-mai ---------------- */

async function loadOrders(tuyChon = {}) {
  dhGanSuKien();
  await dhKhoiPhucLenhTreo(false);

  const imLang = Boolean(tuyChon && tuyChon.imLang);
  if (imLang && dhState.menuMoId) return;

  const seq = ++dhState.listRequest;
  if (!imLang) {
    dhState.dangTai = true;
    dhState.loiTai = null;
    dhVeDanhSach();
  }

  const p = new URLSearchParams();
  if ((dhState.q || "").trim()) p.set("q", dhState.q.trim());
  if (dhState.tu_ngay) p.set("tu_ngay", dhState.tu_ngay);
  if (dhState.den_ngay) p.set("den_ngay", dhState.den_ngay);
  p.set("limit", String(dhState.pageSize));
  p.set("offset", String(Math.max(0, (dhState.page - 1) * dhState.pageSize)));

  if (dhState.kpiNhanh === "cho_duyet") {
    p.append("phe_duyet", "cho_duyet");
  } else if (dhState.kpiNhanh === "da_chot") {
    p.append("thuong_mai", "da_xac_nhan");
    p.append("thuong_mai", "da_ban_giao");
    p.append("thuong_mai", "hoan_tat");
    p.append("dong_bo", "da_dong_bo");
  } else if (dhState.kpiNhanh === "da_giao") {
    p.append("van_chuyen", "giao_thanh_cong");
  } else if (dhState.kpiNhanh === "can_xu_ly") {
    p.set("can_xu_ly", "true");
  }

  for (const key of ["kenh", "phe_duyet", "thuong_mai", "giu_hang", "van_chuyen", "thanh_toan", "doi_tra", "hoan_tien", "dong_bo"]) {
    for (const val of (dhState.boLoc[key] || [])) {
      p.append(key, val);
    }
  }

  try {
    const data = await api(`/don-hang-thuong-mai?${p.toString()}`);
    if (seq !== dhState.listRequest) return;
    dhState.dangTai = false;
    dhState.loiTai = null;
    dhState.items = data.items || [];
    dhState.total = Number(data.total || 0);
    dhState.kpis = data.kpis || null;
    if (Array.isArray(data.available_channels) && data.available_channels.length) {
      dhState.availableChannels = data.available_channels;
    }

    const cBadge = $("#c-donhang");
    if (cBadge) cBadge.textContent = (dhState.kpis && dhState.kpis.cho_duyet) ? String(dhState.kpis.cho_duyet) : "";
    const sum = $("#orderSummary");
    if (sum) {
      sum.textContent = dhCoLoc() ? `${num(dhState.total)} đơn khớp điều kiện lọc` : "";
    }

    dhDamBaoPopoverLoc()?.capNhatHuyHieu(dhState.boLoc);
    dhVeKpi(dhState.kpis);
    dhVeDanhSach();
    dhCapNhatChieuCaoToolbar();

    if (dhState.openId && dhState.detail && !dhState.cheDoSua && typeof dhTaiChiTiet === "function") {
      await dhTaiChiTiet(dhState.openId, false, { lichSu: "none", imLang: true });
    }
  } catch (err) {
    if (seq !== dhState.listRequest) return;
    dhState.dangTai = false;
    dhState.loiTai = window.spPhanTichLoiERP
      ? window.spPhanTichLoiERP(err)
      : { tieuDe: "Không tải được đơn hàng", thongDiep: err?.message || "Lỗi kết nối" };
    dhVeKpi(dhState.kpis);
    dhVeDanhSach();
  }
}

/* ---------------- Gắn sự kiện Module Đơn hàng ---------------- */

function dhTimDonTheoId(orderId) {
  return (dhState.items || []).find((x) => String(x.id) === String(orderId)) || null;
}

function dhGanSuKien() {
  if (dhState.daGanSuKien) {
    dhDamBaoPopoverLoc();
    return;
  }
  const view = $('.view[data-view="donhang"]');
  if (!view) return;
  dhState.daGanSuKien = true;

  dhDamBaoPopoverLoc();

  $("#orderSearch", view)?.addEventListener("input", (e) => {
    clearTimeout(dhState.searchTimer);
    const val = e.target.value || "";
    dhState.searchTimer = setTimeout(() => {
      dhState.q = val.trim();
      dhState.page = 1;
      loadOrders();
    }, 240);
  });

  $("#orderFrom", view)?.addEventListener("change", (e) => {
    dhState.tu_ngay = e.target.value || "";
    if (dhState.tu_ngay && dhState.den_ngay && dhState.tu_ngay > dhState.den_ngay) {
      toast("Ngày bắt đầu không được lớn hơn ngày kết thúc.", true);
      e.target.value = "";
      dhState.tu_ngay = "";
      return;
    }
    dhState.page = 1;
    loadOrders();
  });

  $("#orderTo", view)?.addEventListener("change", (e) => {
    dhState.den_ngay = e.target.value || "";
    if (dhState.tu_ngay && dhState.den_ngay && dhState.tu_ngay > dhState.den_ngay) {
      toast("Ngày bắt đầu không được lớn hơn ngày kết thúc.", true);
      e.target.value = "";
      dhState.den_ngay = "";
      return;
    }
    dhState.page = 1;
    loadOrders();
  });

  $("#orderReset", view)?.addEventListener("click", () => dhDatLaiBoLoc());

  $("#dhNutTaoDon", view)?.addEventListener("click", (e) => {
    if (typeof window.donTaoMoTuDanhSach === "function") {
      window.donTaoMoTuDanhSach(e.currentTarget);
    }
  });

  view.addEventListener("click", (e) => {
    const kpiBtn = e.target.closest("[data-dh-kpi]");
    if (kpiBtn) {
      const ma = kpiBtn.dataset.dhKpi || "all";
      dhState.kpiNhanh = (dhState.kpiNhanh === ma && ma !== "all") ? "all" : ma;
      dhState.page = 1;
      loadOrders();
      return;
    }

    if (e.target.closest("[data-dh-tai-lai]")) {
      loadOrders();
      return;
    }

    if (e.target.closest("[data-dh-xoa-loc]")) {
      dhDatLaiBoLoc();
      return;
    }

    if (e.target.closest("[data-dh-kiem-lenh-treo]")) {
      dhKhoiPhucLenhTreo(true).then(() => loadOrders({ imLang: true }));
      return;
    }

    const nutDoiSoatTreo = e.target.closest("[data-dh-doi-soat-treo]");
    if (nutDoiSoatTreo) {
      dhThucThiDoiSoatDon(nutDoiSoatTreo.dataset.dhDoiSoatTreo);
      return;
    }

    const nutMenu = e.target.closest("[data-dh-menu]");
    if (nutMenu) {
      e.stopPropagation();
      const oid = nutMenu.dataset.dhMenu;
      const pop = nutMenu.parentElement?.querySelector(".kho-menu-pop");
      const dangMo = pop && !pop.hidden;
      dhDongMenuBaCham();
      if (pop && !dangMo) {
        pop.hidden = false;
        nutMenu.setAttribute("aria-expanded", "true");
        dhState.menuMoId = oid;
      }
      return;
    }

    const pageBtn = e.target.closest("[data-opage]");
    if (pageBtn && !pageBtn.disabled) {
      const p = Number(pageBtn.dataset.opage);
      if (Number.isFinite(p) && p >= 1 && p !== dhState.page) {
        dhState.page = p;
        loadOrders();
      }
      return;
    }

    const nutXem = e.target.closest("[data-dh-xem]");
    if (nutXem) {
      dhDongMenuBaCham();
      dhState.quayVe = nutXem;
      dhTaiChiTiet(nutXem.dataset.dhXem, true);
      return;
    }

    const nutSua = e.target.closest("[data-dh-sua]");
    if (nutSua) {
      dhDongMenuBaCham();
      dhState.quayVe = nutSua;
      dhTaiChiTiet(nutSua.dataset.dhSua, true, { moCheDoSua: true });
      return;
    }

    const nutDuyet = e.target.closest("[data-dh-duyet]");
    if (nutDuyet) {
      dhDongMenuBaCham();
      if (typeof window.dhMoHopDuyetDon === "function") {
        window.dhMoHopDuyetDon(nutDuyet.dataset.dhDuyet, dhTimDonTheoId(nutDuyet.dataset.dhDuyet), nutDuyet);
      }
      return;
    }

    const nutThu = e.target.closest("[data-dh-thu-tien]");
    if (nutThu) {
      dhDongMenuBaCham();
      if (typeof window.dhMoModalThanhToan === "function") {
        window.dhMoModalThanhToan(nutThu.dataset.dhThuTien, dhTimDonTheoId(nutThu.dataset.dhThuTien), nutThu);
      }
      return;
    }

    const nutBanGiao = e.target.closest("[data-dh-ban-giao]");
    if (nutBanGiao) {
      dhDongMenuBaCham();
      if (typeof window.dhMoModalBanGiao === "function") {
        window.dhMoModalBanGiao(nutBanGiao.dataset.dhBanGiao, dhTimDonTheoId(nutBanGiao.dataset.dhBanGiao), nutBanGiao);
      }
      return;
    }

    const nutDoiSoat = e.target.closest("[data-dh-doi-soat]");
    if (nutDoiSoat) {
      dhDongMenuBaCham();
      dhThucThiDoiSoatDon(nutDoiSoat.dataset.dhDoiSoat);
      return;
    }

    const nutHuy = e.target.closest("[data-dh-huy]");
    if (nutHuy) {
      dhDongMenuBaCham();
      if (typeof window.dhMoModalHuyDon === "function") {
        window.dhMoModalHuyDon(nutHuy.dataset.dhHuy, dhTimDonTheoId(nutHuy.dataset.dhHuy), nutHuy);
      }
      return;
    }

    const card = e.target.closest("[data-dh-card]");
    if (card && !e.target.closest("button, a, input")) {
      dhTaiChiTiet(card.dataset.dhCard, true);
      return;
    }

    const row = e.target.closest("[data-dh-row]");
    if (row && !e.target.closest("button, a, input, .kho-menu-boc")) {
      dhTaiChiTiet(row.dataset.dhRow, true);
    }
  });

  document.addEventListener("click", (e) => {
    if (dhState.menuMoId && !e.target.closest("#orders .kho-menu-boc")) {
      dhDongMenuBaCham();
    }
    const nav = e.target.closest("button[data-view]");
    if (nav && nav.dataset.view !== "donhang" && dhState.openId && typeof dhDongNgan === "function") {
      dhDongNgan({ lichSu: "none" });
    }
  });
}

window.dhXoaPhienUi = function () {
  dhDongMenuBaCham();
  dhXoaLenhTreo();
  if (typeof dhDongNgan === "function") dhDongNgan({ lichSu: "none", khongFocus: true });
  if (typeof window.dhDongTatCaModalPhu === "function") window.dhDongTatCaModalPhu();
  if (typeof window.donTaoDongNgay === "function") window.donTaoDongNgay();
};

queueMicrotask(() => dhGanSuKien());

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

const KNTT_MAU = { thanh_cong: "xanh", loi: "do", chua_kiem_tra: "vang", can_kiem_tra_lai: "vang", chua_cau_hinh: "tat", tat: "tat" };
/* Trạng thái kết nối dịch vụ vẽ bằng CÙNG bộ nhãn màu với trạng thái tài khoản
 * kênh (UX-08-06): người đọc học một bảng màu, không phải hai. */
const KNTT_TT = {
  thanh_cong: "hoat_dong",
  loi: "loi",
  chua_kiem_tra: "canh-bao",
  can_kiem_tra_lai: "canh-bao",
  chua_cau_hinh: "chua_ket_noi",
};

function knttCham(tt, nhan) {
  return `<span class="kn-cham kn-cham--${KNTT_MAU[tt] || "tat"}" title="${esc(nhan || "")}" aria-hidden="true"></span>`;
}

function knttLuc(iso) {
  return iso ? new Date(iso).toLocaleString("vi-VN") : "—";
}

function knttTip(nhan, thanHtml) {
  if (!thanHtml) return "";
  return `<span class="sla-tip-boc">
    <button type="button" class="sla-goi-y" data-sla-tip aria-expanded="false" aria-label="${esc(nhan)}">?</button>
    <span class="sla-tip" role="tooltip">${thanHtml}</span>
  </span>`;
}

function knttTipSua(m) {
  if (!m || !m.sua_boi) return "";
  return `<span class="sla-tip__y">Cập nhật gần nhất: ${esc(m.sua_boi)} lúc ${esc(knttLuc(m.sua_luc))}.</span>`;
}

const KNTT_TRUONG_RONG = new Set(["ERPNEXT_URL", "GHN_API_URL", "GHTK_API_URL", "GHTK_LAY_DIA_CHI", "PUBLIC_BASE_URL"]);
const KNTT_MO_TA_NGAN = {
  ERPNEXT_URL: "Địa chỉ gốc máy chủ ERPNext dùng để đồng bộ giá, tồn kho và đơn hàng.",
  ERPNEXT_API_KEY: "API Key tạo trong ERPNext (User → API Access). Khóa được mã hóa trong CSDL.",
  ERPNEXT_API_SECRET: "API Secret đi kèm API Key ERPNext. Khóa được mã hóa trong CSDL.",
  ERP_MA_KHO: "Tên kho (Warehouse) trong ERPNext dùng để đọc tồn kho khả dụng (actual_qty - reserved_qty).",
  ERP_PRICELIST: "Tên bảng giá bán lẻ (Price List) trong ERPNext dùng để tra giá sản phẩm.",
  GHN_API_URL: "Máy chủ API chính thức của GHN: chọn Sandbox để thử nghiệm hoặc Production khi vận hành thật.",
  GHN_TOKEN: "Token tích hợp từ cổng đối tác Giao Hàng Nhanh. Khóa được mã hóa trong CSDL.",
  GHN_SHOP_ID: "Mã cửa hàng (Shop ID) trên tài khoản Giao Hàng Nhanh.",
  GHTK_API_URL: "Máy chủ API chính thức của GHTK: chọn Staging để thử nghiệm hoặc Production khi vận hành thật.",
  GHTK_MA_DOI_TAC: "Mã định danh nguồn gửi (X-Client-Source) của đối tác GHTK nếu có.",
  PUBLIC_BASE_URL: "Tên miền HTTPS công khai trỏ về máy chủ này để sinh OAuth Callback URL và Webhook URL. Không chấp nhận HTTP hay địa chỉ nội bộ.",
  META_APP_ID: "App ID trên Meta Developers, dùng chung cho đăng nhập OAuth Facebook/Instagram và đăng ký webhook ứng dụng.",
  META_APP_SECRET: "App Secret đi kèm Meta App ID, dùng đổi token OAuth và xác minh chữ ký webhook. Khóa được mã hóa trong CSDL.",
  ZALO_OA_APP_ID: "App ID trên Zalo Developers, dùng cho luồng cấp quyền OAuth Zalo OA.",
  ZALO_OA_SECRET_KEY: "Secret Key ứng dụng trên Zalo Developers, dùng đổi mã OAuth và làm mới token. Khóa được mã hóa trong CSDL.",
};
const KNTT_MA_NEN_TANG = new Set(["dia_chi_cong_khai", "ung_dung_meta", "ung_dung_zalo_oa"]);
const KNTT_NHAN_KIEM = {
  dia_chi_cong_khai: "Kiểm tra định dạng",
  ung_dung_meta: "Kiểm tra ứng dụng",
  ung_dung_zalo_oa: "Kiểm tra cấu hình",
};
const KNTT_TIP_KIEM = {
  dia_chi_cong_khai:
    '<span class="sla-tip__y"><b>Kiểm tra định dạng</b> xác minh cú pháp HTTPS và chặn địa chỉ nội bộ — KHÔNG kiểm tra tên miền có truy cập được từ Internet hay không.</span>'
    + '<span class="sla-tip__y"><b>Lưu thay đổi</b> lưu vào CSDL và cập nhật ngay OAuth Callback / Webhook URL trên mọi tiến trình.</span>',
  ung_dung_meta:
    '<span class="sla-tip__y"><b>Kiểm tra ứng dụng</b> gọi yêu cầu chỉ đọc tới Meta Graph API để xác nhận cặp App ID / App Secret hợp lệ — không tự kết nối Trang hay đăng ký webhook.</span>'
    + '<span class="sla-tip__y"><b>Lưu thay đổi</b> lưu mã hóa vào CSDL, đồng bộ cho mọi tiến trình và không xóa hay ghi đè tài khoản đang có.</span>',
  ung_dung_zalo_oa:
    '<span class="sla-tip__y"><b>Kiểm tra cấu hình</b> chỉ xem đã nhập đủ và đúng hình dạng (App ID là dãy chữ số) — KHÔNG hỏi Zalo. Zalo OA chưa hỗ trợ xác minh Secret Key trước khi OAuth: sai hay đúng chỉ biết khi cấp quyền nối OA.</span>'
    + '<span class="sla-tip__y"><b>Lưu thay đổi</b> lưu mã hóa vào CSDL, đồng bộ cho mọi tiến trình và không xóa hay ghi đè tài khoản OA đang có.</span>',
};
const KNTT_NHAN_CHON = {
  "https://dev-online-gateway.ghn.vn/shiip/public-api/v2": "Thử nghiệm (Sandbox) — dev-online-gateway.ghn.vn",
  "https://online-gateway.ghn.vn/shiip/public-api/v2": "Thực tế (Production) — online-gateway.ghn.vn",
  "https://services-staging.ghtklab.com": "Thử nghiệm (Staging) — services-staging.ghtklab.com",
  "https://services.giaohangtietkiem.vn": "Thực tế (Production) — services.giaohangtietkiem.vn",
};

function knttDongNguon(m, vaultSanSang = true) {
  if (m && m.loi_csdl) {
    return `<span class="row__sub row__sub--loi" title="${esc(m.loi_csdl)}">Lỗi đọc/giải mã CSDL</span>`;
  }
  const nguon = {
    csdl: "Đã lưu cấu hình",
    env: "Dùng cấu hình dự phòng",
    trong: "Chưa cấu hình",
  }[m.nguon] || "";
  const luuEnv = vaultSanSang && m.nguon === "env" && !m.bi_mat && String(m.hien || "").trim()
    ? ` <button type="button" class="btn btn--sm btn--ghost" data-kntt-luu-env="${esc(m.khoa)}"
         aria-label="Lưu cấu hình ${esc(m.nhan || m.khoa)}"
         title="Lưu giá trị dự phòng hiện tại vào CSDL">Lưu cấu hình</button>` : "";
  const xoa = m.nguon === "csdl"
    ? ` <button type="button" class="btn btn--sm btn--ghost" data-kntt-xoa="${esc(m.khoa)}"
         title="Xóa bản lưu trong CSDL để quay về cấu hình dự phòng (mặc định máy chủ)">Khôi phục cấu hình dự phòng</button>` : "";
  return `<span class="row__sub"><span>${esc(nguon)}</span>${luuEnv}${xoa}</span>`;
}

/* Ô nhập của một trường. Ô BÍ MẬT là password và KHÔNG có value: khi đã có
 * giá trị, khoá ô và chỉ hiện dấu chấm + nhãn nguồn đúng thực tế + nút "Chỉnh sửa". */
function knttO(m, vaultSanSang = true) {
  const id = `kntt-${m.khoa}`;
  const moTa = m.y_nghia || KNTT_MO_TA_NGAN[m.khoa] || "";
  const tipHtml = (moTa ? `<span class="sla-tip__y">${esc(moTa)}</span>` : "")
    + (m.loi_csdl ? `<span class="sla-tip__y">${esc(m.loi_csdl)}</span>` : "")
    + knttTipSua(m);
  const nhan = `<div class="kntt-o__nhan">${m.bi_mat && m.da_dat
    ? `<span>${esc(m.nhan)}</span>` : `<label for="${esc(id)}">${esc(m.nhan)}</label>`}${
    knttTip(`Giải thích ${m.nhan}`, tipHtml)}</div>`;
  let o;
  if (m.chon && m.chon.length) {
    const coSan = !m.hien || m.chon.includes(m.hien);
    const tuyChon = [
      ...(coSan ? [] : [`<option value="${esc(m.hien)}" selected>${esc(m.hien)} (hiện hành)</option>`]),
      ...m.chon.map((c) => `<option value="${esc(c)}"${c === m.hien ? " selected" : ""}>${esc(KNTT_NHAN_CHON[c] || c)}</option>`),
    ].join("");
    o = `<select id="${esc(id)}" data-kntt-khoa="${esc(m.khoa)}">${tuyChon}</select>`;
  } else if (m.bi_mat) {
    const tagBiMat = m.nguon === "csdl"
      ? '<span class="tag tag--auto">Đã lưu cấu hình</span>'
      : '<span class="tag tag--plain">Cấu hình dự phòng</span>';
    o = `<span data-kntt-bi-mat>
      ${m.da_dat ? `<span class="kntt-bimat-luu" data-kntt-da-luu><span aria-hidden="true">••••••••</span>
        ${tagBiMat}
        <button type="button" class="btn btn--sm btn--ghost" data-kntt-sua-bi-mat
          aria-label="Chỉnh sửa ${esc(m.nhan)}">Chỉnh sửa</button></span>` : ""}
      <span class="kntt-bimat-nhap" data-kntt-nhap-bi-mat${m.da_dat ? " hidden" : ""}>
        <input id="${esc(id)}" type="password" autocomplete="off" data-kntt-khoa="${esc(m.khoa)}"
          aria-label="${esc(m.nhan)} mới"${m.da_dat ? " disabled" : ""}
          placeholder="${m.da_dat ? "Nhập giá trị mới; để trống để giữ nguyên" : "Chưa cấu hình — nhập giá trị"}">
        ${m.da_dat ? '<button type="button" class="btn btn--sm btn--ghost" data-kntt-huy-bi-mat>Hủy chỉnh sửa</button>' : ""}
      </span></span>`;
  } else {
    o = `<input id="${esc(id)}" type="text" autocomplete="off" data-kntt-khoa="${esc(m.khoa)}" value="${esc(m.hien || "")}">`;
  }
  return `<div class="field kntt-o${KNTT_TRUONG_RONG.has(m.khoa) ? " field--wide" : ""}">${nhan}${o}
    <div class="kntt-nguon">${knttDongNguon(m, vaultSanSang)}</div></div>`;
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

function knttKetQuaKiemKhoi(k) {
  const lop = k ? (!k.ok ? " kntt-kiem-cuoi--loi" : (!k.con_hieu_luc ? " kntt-kiem-cuoi--cu" : "")) : "";
  return `<div class="kntt-kiem-cuoi${lop}">${knttKetQuaKiem(k)}</div>`;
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
let knttNtMo = null;
let knttWhMo = null;

function knttCotTaiKhoanNenTang(tk) {
  if (!tk) return "";
  const hd = Number(tk.hoat_dong || 0);
  const bat = Number(tk.dang_bat || 0);
  const tong = Number(tk.tong || 0);
  let lop = "knh-tt--chua_ket_noi";
  let nhan = "Chưa có tài khoản";
  if (hd > 0) {
    lop = "knh-tt--hoat_dong";
    nhan = bat > hd ? `${hd}/${bat} hoạt động` : `${hd} hoạt động`;
  } else if (bat > 0) {
    /* "N đang bật" đếm cả tài khoản đang lỗi / cần xác thực lại (mọi thứ chưa
     * tạm ngắt), nên một WhatsApp hỏng hiện ở đây là "1 đang bật" trong khi
     * bảng bên dưới tô nó đỏ. Cùng một thước với nhánh trên: hoạt động / chưa
     * tạm ngắt. */
    lop = "knh-tt--canh-bao";
    nhan = `0/${bat} hoạt động`;
  } else if (tong > 0) {
    lop = "knh-tt--tam_ngat";
    nhan = `${tong} tạm ngắt`;
  }
  return `<span class="knh-dv__cot" data-kntt-cot="tai-khoan">
    <span class="knh-dv__nhan">Tài khoản</span>
    <span class="knh-tt ${lop}">${esc(nhan)}</span>
  </span>`;
}

function knttKhoiUrlNenTang(urls) {
  if (!Array.isArray(urls) || !urls.length) return "";
  return `<div class="kn-tlnt__urls">${urls.map((u) => `<div class="kn-tlnt__url-dong">
    <span class="kn-tlnt__url-nhan"><b>${esc(u.nhan)}</b>${
      u.ghi_chu ? knttTip(`Giải thích ${u.nhan}`, `<span class="sla-tip__y">${esc(u.ghi_chu)}</span>`) : ""}</span>
    <span class="kn-tlnt__url-gt"><code>${esc(u.url)}</code>${
      u.chep_duoc ? `<button type="button" class="btn btn--sm btn--ghost" data-kntt-chep-url="${esc(u.url)}">Sao chép</button>` : ""}</span>
  </div>`).join("")}</div>`;
}

/* Tổng quan chế độ đang dùng trong nghiệp vụ (KN-03 / KN-05.1) — đọc từ Backend. */
function knttTongQuanVanHanh(vh) {
  if (!vh || !vh.erp || !vh.van_chuyen) return "";
  const erp = vh.erp;
  const vc = vh.van_chuyen;
  const erpTip = `<span class="sla-tip__y">Xác định bởi <code>ERP_LOAI</code> trong mặc định máy chủ (${esc(erp.ma)})${erp.dich_day_don
    ? ` cùng <code>ERP_DICH_DAY_DON</code> (${esc(erp.dich_day_don)}): giá, tồn kho và danh mục đọc từ kho của hệ thống, ERPNext chỉ nhận đơn đã chốt`
    : ""}. Đẩy đơn sang ERP hiện đang <b>${erp.ghi_don ? "BẬT" : "tắt"}</b>.</span>`
    + '<span class="sla-tip__y">Kiểm tra kết nối thành công hoặc thất bại không tự đổi nguồn dữ liệu ERP.</span>';
  const vcNguon = vc.nguon === "csdl" ? "Đã lưu cấu hình trong CSDL"
    : (vc.nguon === "env" ? "Đang dùng mặc định máy chủ" : "Chưa kích hoạt hãng nào");
  const vcTip = `<span class="sla-tip__y">${esc(vcNguon)}. Chỉ sử dụng một hãng vận chuyển tại một thời điểm cho các vận đơn tạo mới (GHN, GHTK hoặc Không sử dụng).</span>`
    + '<span class="sla-tip__y">Vận hành thực tế sử dụng máy chủ Production chính thức. Chuyển đổi hoặc ngừng sử dụng không xóa thông tin kết nối và vẫn bảo toàn vận đơn cũ để tra cứu, nhận webhook và đối soát.</span>'
    + (vc.la_mo_phong
      ? '<span class="sla-tip__y">Mặc định máy chủ đang đặt <code>mock</code> (dành cho kiểm thử kỹ thuật) — trên giao diện vận hành được coi là chưa sử dụng dịch vụ vận chuyển.</span>'
      : "");
  const vcMt = vc.moi_truong && vc.moi_truong.ma === "sandbox"
    ? ` <span class="knh-tt knh-tt--canh-bao">${esc(vc.moi_truong.nhan)}</span>`
    : (vc.dang_dung && vc.moi_truong
      ? ` <span class="knh-tt knh-tt--mt-that">${esc(vc.moi_truong.nhan)}</span>`
      : "");
  return `<div class="kntt-tongquan">
    <div class="kntt-tongquan__muc">
      <span class="kntt-tongquan__nhan">Nguồn dữ liệu ERP ${knttTip("Giải thích Nguồn dữ liệu ERP", erpTip)}</span>
      <span class="kntt-tongquan__gt"><b>${esc(erp.nhan)}</b></span>
    </div>
    <div class="kntt-tongquan__muc">
      <span class="kntt-tongquan__nhan">Đơn vị vận chuyển ${knttTip("Giải thích Đơn vị vận chuyển", vcTip)}</span>
      <span class="kntt-tongquan__gt"><b>${esc(vc.nhan)}</b>${vcMt}</span>
    </div>
  </div>`;
}

/* Một dịch vụ = một bảng gập. Đầu bảng tách rõ hai chiều độc lập (KN-03 / KN-05.1):
 * Kết nối (đã cấu hình / kiểm tra / lỗi / cần kiểm tra lại) và Sử dụng
 * (được kích hoạt dùng trong nghiệp vụ hay không). Webhook nằm trong "Chi tiết nâng cao". */
function knttTheDichVu(dv, vaultSanSang = true, nhom = "tich_hop") {
  const laNenTang = nhom === "nen_tang" || KNTT_MA_NEN_TANG.has(dv.ma);
  const laVanChuyen = dv.ma === "ghn" || dv.ma === "ghtk";
  const mo = (laNenTang ? knttNtMo : knttDvMo) === dv.ma;
  const wh = dv.webhook;
  const kn = dv.ket_noi || (dv.kiem_duoc ? { ma: dv.trang_thai, nhan: dv.nhan_trang_thai } : null);
  const sd = dv.su_dung || null;
  const mt = dv.moi_truong || null;
  const canProd = Boolean(laVanChuyen && sd && sd.can_chuyen_production);
  const cotTrangThai = [
    kn ? `<span class="knh-dv__cot" data-kntt-cot="ket-noi">
      <span class="knh-dv__nhan">${laNenTang ? "Cấu hình" : "Kết nối"}</span>
      <span class="knh-tt knh-tt--${KNTT_TT[kn.ma] || "chua_ket_noi"}">${esc(kn.nhan)}</span>
    </span>` : "",
    laNenTang && dv.tai_khoan_lien_quan ? knttCotTaiKhoanNenTang(dv.tai_khoan_lien_quan) : "",
    sd ? `<span class="knh-dv__cot" data-kntt-cot="su-dung">
      <span class="knh-dv__nhan">Sử dụng</span>
      <span class="knh-tt ${sd.dang_dung ? "knh-tt--su-dung" : "knh-tt--tam_ngat"}">${esc(sd.nhan)}</span>
    </span>` : "",
    mt && mt.ma === "sandbox" ? `<span class="knh-dv__cot" data-kntt-cot="moi-truong">
      <span class="knh-dv__nhan">Môi trường</span>
      <span class="knh-tt knh-tt--canh-bao">${esc(mt.nhan)}</span>
    </span>` : "",
  ].filter(Boolean).join("");
  const canhBaoWh = Array.isArray(wh?.canh_bao) ? wh.canh_bao : [];
  const coSuaCauHinh = typeof coQuyen === "function" ? coQuyen("cau_hinh.sua") : true;
  const whMo = knttWhMo === dv.ma;
  const webhook = wh ? (laVanChuyen ? `
    <details class="knh-nangcao kntt-webhook" data-kntt-wh-acc="${esc(dv.ma)}"${whMo ? " open" : ""}>
      <summary>Chi tiết nâng cao: webhook nhận vào ${knttThongKeNgan(wh.thong_ke)}</summary>
      <div class="kntt-wh-than">
        ${canhBaoWh.length ? `<div class="kntt-wh-canhbao" role="alert">${canhBaoWh.map((cb) => `<p>⚠ ${esc(cb)}</p>`).join("")}</div>` : ""}
        ${coSuaCauHinh ? `
          <label class="field">
            <span>Địa chỉ máy chủ công khai (HTTPS)</span>
            <input type="url" autocomplete="off" data-kntt-wh-base="${esc(dv.ma)}" value="${esc(wh.dia_chi_cong_khai || "")}" placeholder="https://cskh.tenmien.vn"${vaultSanSang ? "" : " disabled"}>
          </label>` : `
          <div class="kntt-wh-muc">
            <span class="kntt-wh-muc__nhan">Địa chỉ máy chủ công khai</span>
            <code>${esc(wh.dia_chi_cong_khai || "Chưa cấu hình")}</code>
          </div>`}
        <div class="field">
          <span class="kntt-wh-nhan-hang">
            <span>Token bảo mật webhook</span>
            <span class="knh-tt ${wh.bi_mat?.da_dat ? "knh-tt--hoat_dong" : "knh-tt--canh-bao"}">${wh.bi_mat?.da_dat ? `Đã đặt (${esc(wh.bi_mat.hien)})` : "Chưa đặt"}</span>
          </span>
          ${coSuaCauHinh ? `
            <div class="kntt-wh-token-row">
              <input type="password" autocomplete="new-password" data-kntt-wh-secret="${esc(dv.ma)}" placeholder="${wh.bi_mat?.da_dat ? "Để trống để giữ token hiện tại" : "Nhập tối thiểu 16 ký tự hoặc bấm Sinh token mới"}"${vaultSanSang ? "" : " disabled"}>
              <button type="button" class="btn btn--sm" data-kntt-wh-sinh="${esc(dv.ma)}"${vaultSanSang ? "" : " disabled"}>Sinh token mới</button>
            </div>` : ""}
        </div>
        ${coSuaCauHinh && !vaultSanSang ? '<p class="row__sub">Máy chủ chưa bật mã hóa bí mật — cấu hình qua biến môi trường trên máy chủ.</p>' : ""}
        <div class="kntt-wh-muc">
          <span class="kntt-wh-muc__nhan">Webhook URL (token đã che)</span>
          <div class="kntt-wh-url"><code>${esc(wh.url)}</code></div>
          ${coSuaCauHinh ? '<p class="row__sub">URL đầy đủ kèm token chỉ hiện một lần, ngay sau khi bấm «Sinh token mới». Lỡ mất thì sinh token mới rồi đăng ký lại với hãng — hệ thống không hiện lại token đã lưu.</p>' : ""}
        </div>
        ${coSuaCauHinh ? `
          <div class="rowbtns">
            <button type="button" class="btn btn--sm btn--primary" data-kntt-wh-luu="${esc(dv.ma)}"${vaultSanSang ? "" : " disabled"}>Lưu cấu hình</button>
          </div>` : ""}
        <div class="kntt-wh-lichsu">
          <div class="kntt-wh-lichsu__dau">
            <span class="kntt-wh-muc__nhan">Trạng thái và lịch sử nhận</span>
            <button type="button" class="btn btn--sm" data-kntt-lswh="${esc(dv.ma)}">Lịch sử nhận</button>
          </div>
          ${knttThongKe(wh.thong_ke)}
          <div data-kntt-lswh-o="${esc(dv.ma)}"></div>
        </div>
      </div>
    </details>` : `
    <details class="knh-nangcao kntt-webhook" data-kntt-wh-acc="${esc(dv.ma)}"${whMo ? " open" : ""}>
      <summary>Chi tiết nâng cao: webhook nhận vào ${knttThongKeNgan(wh.thong_ke)}</summary>
      <div class="kntt-wh-url"><code>${esc(wh.url)}</code></div>
      <p class="row__sub">${esc(wh.xac_minh)}</p>
      <p class="row__sub">Sự kiện: ${wh.su_kien.map(esc).join(", ")}</p>
      ${knttThongKe(wh.thong_ke)}
      <div class="rowbtns"><button type="button" class="btn btn--sm" data-kntt-lswh="${esc(dv.ma)}">Lịch sử nhận</button></div>
      <div data-kntt-lswh-o="${esc(dv.ma)}"></div>
    </details>`) : "";
  /* Giữ hiển thị trực tiếp các cảnh báo vận hành / nguy cơ tạo vận đơn thật;
   * bỏ câu ghi chú lặp lại "có hiệu lực ngay" vì đã đưa vào dấu hỏi (?). */
  const canhBao = (dv.ghi_chu || []).filter((g) => !/hiệu lực ngay/i.test(g));
  const nhanKiem = KNTT_NHAN_KIEM[dv.ma] || "Kiểm tra kết nối";
  const nhanLuu = canProd ? "Lưu cấu hình Production" : "Lưu cấu hình";
  let nutSuDung = "";
  if (laVanChuyen && sd) {
    if (sd.dang_dung) {
      nutSuDung = `<button type="button" class="btn btn--sm btn--ghost" data-kntt-vc-dung="none">Ngừng sử dụng</button>`;
    } else {
      const lyDo = sd.ly_do_chua_duoc_su_dung || "Cần hoàn tất cấu hình Production và kiểm tra kết nối thành công trước khi sử dụng.";
      nutSuDung = `<button type="button" class="btn btn--sm btn--go" data-kntt-vc-dung="${esc(dv.ma)}"${
        sd.co_the_su_dung ? "" : ` disabled title="${esc(lyDo)}"`
      }>Sử dụng</button>`;
    }
  }
  const tipCuoi = KNTT_TIP_KIEM[dv.ma]
    || (laVanChuyen
      ? ('<span class="sla-tip__y"><b>Kiểm tra kết nối</b> kiểm tra trực tiếp trên máy chủ <b>Production</b> chính thức và không tự lưu hay tự kích hoạt.</span>'
        + '<span class="sla-tip__y"><b>Lưu cấu hình</b> lưu mã hóa vào CSDL và đồng bộ cho mọi tiến trình.</span>'
        + '<span class="sla-tip__y"><b>Sử dụng / Ngừng sử dụng</b> chỉ mở sau khi kiểm tra kết nối thành công trên Production; chuyển hãng chỉ áp dụng cho vận đơn mới.</span>'
        + (sd && !sd.dang_dung && !sd.co_the_su_dung && sd.ly_do_chua_duoc_su_dung
          ? `<span class="sla-tip__y"><b>Chưa thể kích hoạt:</b> ${esc(sd.ly_do_chua_duoc_su_dung)}</span>` : ""))
      : ('<span class="sla-tip__y"><b>Kiểm tra kết nối</b> chạy bằng giá trị đang nhập (ô trống dùng giá trị hiện hành) và không tự lưu.</span>'
        + '<span class="sla-tip__y"><b>Lưu thay đổi</b> chỉ lưu các ô bạn vừa sửa vào CSDL và tự đồng bộ cho các tiến trình ở lượt nghiệp vụ tiếp theo.</span>'));
  return `<section class="kntt-the knh-dv${mo ? " is-mo" : ""}${canProd ? " is-can-prod" : ""}" data-kntt-dv="${esc(dv.ma)}">
    <button type="button" class="knh-dv__dau" data-knh-dv-mo="${esc(dv.ma)}" aria-expanded="${mo ? "true" : "false"}"
      aria-controls="knh-dv-${esc(dv.ma)}">
      <span class="knh-dv__ten"><b>${esc(dv.ten)}</b><small>${esc(dv.mo_ta)}</small></span>
      ${cotTrangThai ? `<span class="knh-dv__tt">${cotTrangThai}</span>` : ""}
      <span class="knh-dv__mo">${mo ? "Đóng" : "Mở cấu hình"}</span>
    </button>
    <div class="knh-dv__than" id="knh-dv-${esc(dv.ma)}"${mo ? "" : " hidden"}>
      ${dv.kiem_duoc ? knttKetQuaKiemKhoi(dv.kiem) : ""}
      ${canhBao.length ? `<ul class="knh-ghi-chu">${canhBao.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` : ""}
      ${dv.thieu.length ? `<p class="knh-thieu"><b>Còn thiếu:</b> ${dv.thieu.map(esc).join(", ")}</p>` : ""}
      <div class="kntt-truong kntt-truong--luoi">${dv.truong.map((m) => knttO(m, vaultSanSang)).join("")}</div>
      ${knttKhoiUrlNenTang(dv.url_lien_quan)}
      <div class="kntt-cuoi">
        <div class="rowbtns">
          ${dv.kiem_duoc ? `<button type="button" class="btn btn--sm" data-kntt-kiem="${esc(dv.ma)}">${esc(nhanKiem)}</button>` : ""}
          <button type="button" class="btn btn--sm btn--primary" data-kntt-luu="${esc(dv.ma)}">${esc(laVanChuyen ? nhanLuu : "Lưu thay đổi")}</button>
          ${nutSuDung}
          ${knttTip(`Giải thích ${nhanKiem} và thao tác cấu hình`, tipCuoi)}
        </div>
        <span class="row__sub" data-kntt-kq="${esc(dv.ma)}" aria-live="polite"></span>
      </div>
      ${webhook}
    </div>
  </section>`;
}

/* URL webhook ĐẦY ĐỦ (kèm token) của các hãng vận chuyển — HIỆN MỘT LẦN.
 *
 * Máy chủ chỉ trả `url_day_du_mot_lan` trong đúng câu trả lời của lượt
 * «Sinh token mới» và không có đường nào đọc lại (luật 1 đầu
 * agent/api/integrations/ket_noi_tich_hop.py). Nhánh KN-05.2 từng có nút
 * «Sao chép URL» gọi máy chủ đọc token từ kho ra mỗi lần bấm: một phiên quản
 * trị bị chiếm là kẻ ấy lấy được token và giả webhook của hãng (đánh dấu
 * "hoàn về", cộng hàng vào kho).
 *
 * Vì thế khối này chỉ sống trong DOM của thẻ: KHÔNG cất URL vào biến mô-đun,
 * `state` hay bộ nhớ trình duyệt. Lần dựng lại kế tiếp (`napLai` gán lại
 * innerHTML) là nó mất — đúng ý, và câu chữ trong khối nói trước điều đó.
 * Hai hãng dùng CHUNG một token, nên sinh ở thẻ GHN cũng làm URL đang đăng ký
 * bên GHTK chết: hiện đủ URL của mọi hãng, hãng đang mở đứng đầu. */
function knttKhoiUrlMotLan(hang, urls) {
  const thuTu = Object.keys(urls).sort((a, b) => (a === hang ? -1 : (b === hang ? 1 : a.localeCompare(b))));
  return `<div class="kntt-wh-canhbao" role="status" data-kntt-wh-mot-lan="${esc(hang)}">
    <p><b>URL webhook đầy đủ — chỉ hiện lần này.</b> Sao chép ngay và dán vào trang quản trị của hãng.
      Hệ thống không lưu bản rõ và không hiện lại: bấm Lưu, Kiểm tra, Tải lại hoặc tải lại trang là ô dưới đây biến mất.
      Lỡ mất thì bấm «Sinh token mới» rồi đăng ký lại với hãng.</p>
    ${thuTu.length > 1 ? "<p>Các hãng dùng chung một token: URL cũ đã đăng ký ở <b>mọi</b> hãng dưới đây đều hết hiệu lực, cần dán lại từng nơi.</p>" : ""}
    ${thuTu.map((ma) => `<div class="field">
      <span class="kntt-wh-muc__nhan">URL đăng ký với ${esc(ma.toUpperCase())}</span>
      <div class="kntt-wh-token-row">
        <input type="text" readonly autocomplete="off" spellcheck="false" data-kntt-wh-mot-lan-url="${esc(ma)}"
          value="${esc(urls[ma])}" aria-label="URL webhook đầy đủ cho ${esc(ma.toUpperCase())} — chỉ hiện lần này">
        <button type="button" class="btn btn--sm" data-kntt-wh-mot-lan-chep="${esc(ma)}">Sao chép</button>
      </div>
    </div>`).join("")}
    <div class="rowbtns">
      <button type="button" class="btn btn--sm btn--ghost" data-kntt-wh-mot-lan-an="${esc(hang)}">Đã dán xong — ẩn URL</button>
    </div>
  </div>`;
}

/* Kênh CŨ (kế thừa, khoá trong .env): còn tài khoản thì vẫn phải
 * thấy được, nhưng gập riêng ở cuối khu vực Kênh — không chen giữa kênh mới. */
function knttKenhCu(ds) {
  if (!ds.length) return "";
  return `<details class="panel knh-kenh-cu" data-kn-mo="kenh-cu"${knMo("kenh-cu")}>
    <summary class="panel__head">Kênh cũ (kế thừa) <span class="panel__note">${ds.length} kênh · cấu hình trên máy chủ</span></summary>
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

async function knttXuLyLoiTacDong(err, thuLaiFn) {
  if (!err || err.ma !== 409 || !err.chi_tiet) return false;
  const maLoi = err.chi_tiet.ma_loi;
  const soTk = Number(err.chi_tiet.so_tai_khoan_anh_huong || 0);
  if (maLoi === "chan_doi_app_id") {
    await hoiHop({
      tieu_de: "Không thể đổi App ID lúc này",
      canh_bao: {
        tieu_de: `Còn ${soTk} tài khoản đang bật thuộc ứng dụng hiện tại`,
        muc: [err.message],
      },
      nut: "Đã hiểu",
      an_huy: true,
    });
    return true;
  }
  if (maLoi === "chan_doi_cau_hinh_van_chuyen" || maLoi === "chan_xoa_khi_dang_su_dung") {
    await hoiHop({
      tieu_de: "Không thể thay đổi cấu hình vận chuyển lúc này",
      canh_bao: {
        tieu_de: "Bảo toàn vận đơn hiện có",
        muc: [err.message],
      },
      nut: "Đã hiểu",
      an_huy: true,
    });
    return true;
  }
  if (maLoi === "can_xac_nhan_anh_huong") {
    const ok = await hoiHop({
      tieu_de: "Xác nhận thay đổi cấu hình",
      canh_bao: {
        tieu_de: `Ảnh hưởng tới ${soTk} đối tượng đang hoạt động`,
        muc: [err.message],
      },
      nut: "Xác nhận tiếp tục",
      nguy_hiem: true,
    });
    if (ok) await thuLaiFn();
    return true;
  }
  return false;
}

async function knttDatSuDungVanChuyen(hang, napLai, xacNhan = false) {
  try {
    const r = await api("/ket-noi/van-chuyen/su-dung", {
      method: "PUT",
      body: JSON.stringify({ hang, xac_nhan: xacNhan }),
    });
    toast(hang === "none"
      ? "Đã ngừng sử dụng dịch vụ vận chuyển (thông tin kết nối và vận đơn cũ được giữ nguyên)."
      : `Đã kích hoạt sử dụng ${r.nhan} trên môi trường Production.`);
    await napLai();
  } catch (err) {
    if (err && err.ma === 409 && err.chi_tiet && err.chi_tiet.ma_loi === "can_xac_nhan_van_chuyen") {
      const loai = err.chi_tiet.loai || "";
      const tieuDe = loai === "ngung_su_dung"
        ? "Ngừng sử dụng dịch vụ vận chuyển?"
        : (loai === "chuyen_hang" ? "Chuyển đơn vị vận chuyển?" : "Kích hoạt vận chuyển Production?");
      const nut = loai === "ngung_su_dung"
        ? "Xác nhận ngừng sử dụng"
        : (loai === "chuyen_hang" ? "Xác nhận chuyển hãng" : "Xác nhận sử dụng");
      const ok = await hoiHop({
        tieu_de: tieuDe,
        canh_bao: loai === "ngung_su_dung"
          ? null
          : { tieu_de: "Cảnh báo môi trường Production", muc: [err.message] },
        anh_huong: loai === "ngung_su_dung" ? [err.message] : null,
        nut,
        nguy_hiem: loai !== "ngung_su_dung",
      });
      if (ok) await knttDatSuDungVanChuyen(hang, napLai, true);
      return;
    }
    toast(err.message, true);
  }
}

/* App ID của Meta và Zalo là dãy CHỮ SỐ. Chặn ngay ở đây để câu lỗi hiện cạnh ô
 * đang gõ; máy chủ kiểm lại y như vậy (`_loi_app_id`) vì API còn được gọi bằng
 * script. KHÔNG chép giá trị vào câu lỗi — người ta hay dán nhầm Secret vào ô ID. */
function knttLoiHinhDang(giaTri) {
  for (const [khoa, ten] of [["META_APP_ID", "Meta App ID"], ["ZALO_OA_APP_ID", "Zalo OA App ID"]]) {
    const v = (giaTri || {})[khoa];
    if (v && !/^[0-9]{5,25}$/.test(String(v).trim())) {
      return `${ten} phải là một dãy chữ số (5–25 số), không có chữ hay dấu cách — chép lại từ trang ứng dụng của nền tảng.`;
    }
  }
  return "";
}

/* Dấu đứng trước kết quả kiểm. ✓ là lời hứa "nền tảng đã xác nhận": phép kiểm
 * chỉ xem hình dạng (Zalo OA, địa chỉ công khai) thì không được mang dấu ấy —
 * hai ô gõ bừa từng nhận về "✓ … hợp lệ" (bấm thật 25.12.2026). */
function knttDauKetQua(r) {
  if (!r.ok) return "✗ ";
  return r.chi_kiem_hinh_dang ? "Chỉ kiểm hình dạng — " : "✓ ";
}

async function knttLuu(the, ma, napLai, xacNhan = false) {
  const kq = the.querySelector(`[data-kntt-kq="${ma}"]`);
  const gia_tri = knttGom(the, true);
  const laVanChuyen = ma === "ghn" || ma === "ghtk";
  const canProd = Boolean(laVanChuyen && the.classList && the.classList.contains("is-can-prod"));
  if (!Object.keys(gia_tri).length && !canProd) {
    toast("Chưa đổi ô nào — nhập giá trị rồi bấm Lưu.", true);
    return;
  }
  const loiDang = knttLoiHinhDang(gia_tri);
  if (loiDang) {
    toast(loiDang, true);
    if (kq) kq.textContent = loiDang;
    return;
  }
  try {
    const payload = { gia_tri, xac_nhan_anh_huong: xacNhan };
    if (laVanChuyen) payload.ap_dung_production = true;
    const r = await api(`/ket-noi/dich-vu/${encodeURIComponent(ma)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    if (r.hong.length) {
      const tb = `Lưu được ${r.da_luu.length}, hỏng ${r.hong.length}: ` + r.hong.map((h) => h.loi).join("; ");
      toast(tb, true);
      if (kq) kq.textContent = tb;
      // Ô ĐÃ lưu thì xoá chữ để không trông như chưa lưu; ô hỏng để nguyên cho sửa tiếp.
      r.da_luu.forEach((k) => { const o = the.querySelector(`input[type=password][data-kntt-khoa="${k}"]`); if (o) o.value = ""; });
      if (r.da_luu.length) await napLai();
      return;
    }
    const tb = (typeof KNTT_MA_NEN_TANG !== "undefined" && KNTT_MA_NEN_TANG.has(ma))
      ? `Đã lưu ${r.da_luu.length} trường vào CSDL (tự đồng bộ cho mọi tiến trình).`
      : `Đã lưu ${r.da_luu.length} trường vào CSDL (áp dụng ở lượt nghiệp vụ tiếp theo). Bấm Kiểm tra kết nối để xác nhận.`;
    toast(tb);
    await napLai();
  } catch (e) {
    if (await knttXuLyLoiTacDong(e, () => knttLuu(the, ma, napLai, true))) return;
    toast(e.message, true);
  }
}

async function knttKiem(the, ma, napLai) {
  const kq = the.querySelector(`[data-kntt-kq="${ma}"]`);
  const loiDang = knttLoiHinhDang(knttGom(the, true));
  if (loiDang) {
    if (kq) kq.textContent = "✗ " + loiDang;
    toast(loiDang, true);
    return;
  }
  if (kq) kq.textContent = "đang kiểm…";
  try {
    const body = { gia_tri: knttGom(the, true) };
    if (ma === "ghn" || ma === "ghtk") body.ap_dung_production = true;
    const r = await api(`/ket-noi/dich-vu/${encodeURIComponent(ma)}/kiem-tra`, {
      method: "POST", body: JSON.stringify(body),
    });
    const ghi = r.dung_gia_tri_luu ? "" : " (kiểm bằng giá trị CHƯA LƯU — kết quả không ghi vào trạng thái)";
    const tb = knttDauKetQua(r) + r.chi_tiet + ghi;
    if (r.dung_gia_tri_luu) {
      await napLai();
      /* Khi kết quả đã ghi vào trạng thái (napLai đã vẽ lại knttKetQuaKiem),
       * không nhân đôi cùng một dòng kết quả xuống dưới nút Kiểm tra nữa. */
      if (r.da_ghi !== false) {
        toast(tb, !r.ok);
      } else {
        const kqMoi = document.querySelector(`[data-kntt-kq="${ma}"]`);
        if (kqMoi) kqMoi.textContent = tb;
      }
    } else if (kq) kq.textContent = tb;
  } catch (e) {
    if (kq) kq.textContent = "";
    toast(e.message, true);
  }
}

/* Gắn MỘT lần các bộ nghe sự kiện cho một gốc; `napLai` dựng lại nội dung.
 * Dùng chung với thẻ AI (23-ai-co-ban.js). */
function knttGanSuKien(goc, napLai, nhom = "tich_hop") {
  if (goc._knttDaGan) return;
  goc._knttDaGan = true;
  goc.addEventListener("toggle", (e) => {
    const d = e.target;
    if (d && d.matches && d.matches("[data-kntt-wh-acc]")) {
      knttWhMo = d.open ? String(d.dataset.knttWhAcc || "") : (knttWhMo === d.dataset.knttWhAcc ? null : knttWhMo);
    }
  }, true);
  goc.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b || !goc.contains(b)) return;
    const the = b.closest("[data-kntt-dv]");
    try {
      if (b.dataset.knhDvMo) {
        // Mở bảng này, đóng bảng khác trong cùng nhóm — không dựng lại để ô đang gõ dở
        // ở bảng khác (nếu có) không mất trước khi người dùng quyết định.
        const ma = b.dataset.knhDvMo;
        let dangMo;
        if (nhom === "nen_tang") {
          knttNtMo = knttNtMo === ma ? null : ma;
          dangMo = knttNtMo;
        } else {
          knttDvMo = knttDvMo === ma ? null : ma;
          dangMo = knttDvMo;
        }
        $$("[data-knh-dv-mo]", goc).forEach((n) => {
          const on = n.dataset.knhDvMo === dangMo;
          n.setAttribute("aria-expanded", on ? "true" : "false");
          const mo = n.querySelector(".knh-dv__mo");
          if (mo) mo.textContent = on ? "Đóng" : "Mở cấu hình";
          n.closest(".knh-dv")?.classList.toggle("is-mo", on);
          const than = document.getElementById(n.getAttribute("aria-controls"));
          if (than) than.hidden = !on;
        });
        return;
      }
      if (b.dataset.knttChepUrl) {
        try {
          await navigator.clipboard.writeText(b.dataset.knttChepUrl);
          toast("Đã sao chép địa chỉ.");
        } catch {
          toast("Trình duyệt chặn sao chép — bôi đen địa chỉ rồi Ctrl+C.", true);
        }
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
      if (b.dataset.knttVcDung) {
        b.disabled = true;
        try {
          return await knttDatSuDungVanChuyen(b.dataset.knttVcDung, napLai, false);
        } finally {
          b.disabled = false;
        }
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
        const luuEnv = async (xacNhan) => {
          const r = await api(`/ket-noi/dich-vu/${encodeURIComponent(the.dataset.knttDv)}`, {
            method: "PUT",
            body: JSON.stringify({ gia_tri: { [khoa]: v }, xac_nhan_anh_huong: xacNhan }),
          });
          if (r.hong && r.hong.length) {
            const tb = r.hong.map((h) => h.loi).join("; ");
            toast(tb, true);
            const kq = the.querySelector(`[data-kntt-kq="${the.dataset.knttDv}"]`);
            if (kq) kq.textContent = tb;
            return;
          }
          toast("Đã lưu cấu hình vào CSDL.");
          await napLai();
        };
        b.disabled = true;
        try {
          await luuEnv(false);
        } catch (err) {
          if (!(await knttXuLyLoiTacDong(err, () => luuEnv(true)))) throw err;
        } finally {
          b.disabled = false;
        }
        return;
      }
      if (b.dataset.knttKiem) return await knttKiem(the, b.dataset.knttKiem, napLai);
      if (b.dataset.knttXoa) {
        const khoaXoa = b.dataset.knttXoa;
        const dvMa = the.dataset.knttDv;
        const ok = await hoiHop({
          tieu_de: `Khôi phục cấu hình dự phòng cho ${khoaXoa}?`,
          phu: "Xóa giá trị đang lưu trong CSDL để quay về cấu hình dự phòng (mặc định máy chủ). Nếu không có giá trị dự phòng, trường sẽ về trạng thái Chưa cấu hình cho tới khi bạn nhập lại. Thao tác này không tắt dịch vụ hay xóa tài khoản kênh hiện có.",
          nut: "Khôi phục cấu hình dự phòng",
        });
        if (!ok) return;
        const xoaTruong = async (xacNhan) => {
          const qs = xacNhan ? "?xac_nhan_anh_huong=true" : "";
          await api(`/ket-noi/dich-vu/${encodeURIComponent(dvMa)}/${encodeURIComponent(khoaXoa)}${qs}`, { method: "DELETE" });
          toast("Đã khôi phục cấu hình dự phòng.");
          await napLai();
        };
        try {
          await xoaTruong(false);
        } catch (err) {
          if (!(await knttXuLyLoiTacDong(err, () => xoaTruong(true)))) throw err;
        }
        return;
      }
      if (b.dataset.knttWhMotLanChep) {
        /* Chép từ chính ô đang hiện — KHÔNG gọi máy chủ: không có đường nào
         * đọc lại token đã lưu, và không được có. */
        const hang = b.dataset.knttWhMotLanChep;
        const o = goc.querySelector(`[data-kntt-wh-mot-lan-url="${CSS.escape(hang)}"]`);
        if (!o) return;
        try {
          await navigator.clipboard.writeText(o.value);
          toast(`Đã sao chép URL webhook đầy đủ cho ${hang.toUpperCase()}. Dán vào trang quản trị của hãng.`);
        } catch {
          // Trình duyệt chặn clipboard (trang không HTTPS, thiếu quyền): bôi sẵn để Ctrl+C.
          o.focus();
          o.select();
          toast("Trình duyệt chặn sao chép — URL đã được bôi đen, bấm Ctrl+C.", true);
        }
        return;
      }
      if (b.dataset.knttWhMotLanAn) {
        b.closest("[data-kntt-wh-mot-lan]")?.remove();
        return;
      }
      if (b.dataset.knttWhLuu) {
        const hang = b.dataset.knttWhLuu;
        const baseInp = goc.querySelector(`[data-kntt-wh-base="${CSS.escape(hang)}"]`);
        const secInp = goc.querySelector(`[data-kntt-wh-secret="${CSS.escape(hang)}"]`);
        const payload = {};
        if (baseInp && baseInp.value.trim()) payload.public_base_url = baseInp.value.trim();
        if (secInp && secInp.value.trim()) payload.webhook_secret = secInp.value.trim();
        if (!Object.keys(payload).length) {
          toast("Nhập địa chỉ công khai hoặc token bảo mật mới rồi bấm Lưu.", true);
          return;
        }
        b.disabled = true;
        try {
          knttWhMo = hang;
          await api("/ket-noi/van-chuyen/webhook", {
            method: "PUT",
            body: JSON.stringify(payload),
          });
          if (secInp) secInp.value = "";
          toast(payload.webhook_secret
            ? "Đã lưu và mã hóa token bạn nhập. Hệ thống không hiện lại token: URL đăng ký với hãng là địa chỉ ở mục Webhook URL, thay phần đã che bằng token bạn vừa nhập."
            : "Đã lưu địa chỉ công khai cho webhook vận chuyển. Token bảo mật giữ nguyên.");
          await napLai();
        } finally {
          b.disabled = false;
        }
        return;
      }
      if (b.dataset.knttWhSinh) {
        const hang = b.dataset.knttWhSinh;
        const baseInp = goc.querySelector(`[data-kntt-wh-base="${CSS.escape(hang)}"]`);
        const diaChi = baseInp ? baseInp.value.trim() : "";
        /* Thiếu địa chỉ công khai thì máy chủ không ghép được URL để trả, và nó
         * từ chối (422) thay vì sinh một token không ai từng thấy. Báo ngay tại
         * ô cần điền, trước khi hỏi xác nhận một việc chắc chắn không thành. */
        const baoThieuDiaChi = () => {
          toast("Chưa sinh token: cần địa chỉ máy chủ công khai (HTTPS) để ghép URL webhook. Nhập ô «Địa chỉ máy chủ công khai» rồi bấm «Sinh token mới» lại. Token đang dùng chưa bị thay.", true);
          baseInp?.focus();
        };
        if (baseInp && !diaChi) { baoThieuDiaChi(); return; }
        /* Địa chỉ vừa gõ mà chưa Lưu: gửi KÈM lượt sinh. Không gửi thì người
         * dùng nhìn thấy địa chỉ trong ô mà máy chủ vẫn báo "chưa có địa chỉ",
         * hoặc tệ hơn là ghép URL một-lần từ địa chỉ CŨ. */
        const doiDiaChi = Boolean(baseInp && diaChi && diaChi !== baseInp.defaultValue.trim());
        const ok = await hoiHop({
          tieu_de: "Sinh token bảo mật webhook mới?",
          phu: "Token mới thay thế token cũ ngay lập tức: URL webhook đã đăng ký trên trang quản trị GHN/GHTK hết hiệu lực cho tới khi bạn dán URL mới. URL đầy đủ chỉ hiện MỘT lần ngay sau khi sinh — hãy sẵn sàng sao chép."
            + (doiDiaChi ? ` Địa chỉ công khai mới (${diaChi}) sẽ được lưu cùng lúc.` : ""),
          nut: "Sinh token mới",
          nguy_hiem: true,
        });
        if (!ok) return;
        b.disabled = true;
        try {
          knttWhMo = hang;
          const than = { sinh_moi: true };
          if (doiDiaChi) than.public_base_url = diaChi;
          let r;
          try {
            r = await api("/ket-noi/van-chuyen/webhook", { method: "PUT", body: JSON.stringify(than) });
          } catch (err) {
            if (!err || err.ma !== 422) throw err;
            // 422 = chưa sinh gì. Ô địa chỉ trống → thiếu địa chỉ; có chữ → địa chỉ không hợp lệ.
            if (!diaChi) baoThieuDiaChi();
            else {
              toast(`Chưa sinh token (token đang dùng chưa bị thay). ${err.message}`, true);
              baseInp?.focus();
            }
            return;
          }
          const urls = r && r.url_day_du_mot_lan;
          await napLai();
          if (!urls || !Object.keys(urls).length) {
            toast("Token mới đã được lưu nhưng máy chủ không trả URL đầy đủ. Bấm «Sinh token mới» lần nữa để lấy URL.", true);
            return;
          }
          /* Chèn SAU khi dựng lại: `napLai` gán lại innerHTML nên chèn trước là mất
           * ngay. Không tìm thấy thân thẻ (danh sách không tải lại được) thì đặt ở
           * đầu khu vực — token đã đổi rồi, mất URL lúc này là phải sinh lại. */
          const cho = goc.querySelector(`[data-kntt-wh-acc="${CSS.escape(hang)}"] .kntt-wh-than`) || goc;
          cho.insertAdjacentHTML("afterbegin", knttKhoiUrlMotLan(hang, urls));
          const o = goc.querySelector(`[data-kntt-wh-mot-lan-url="${CSS.escape(hang)}"]`);
          if (o) { o.scrollIntoView({ block: "nearest" }); o.focus(); o.select(); }
          toast("Đã sinh và mã hóa token mới. URL webhook đầy đủ đang hiện trong thẻ — sao chép ngay, chỉ hiện lần này.");
        } finally {
          b.disabled = false;
        }
        return;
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
  const napLai = async (lamMoiSucKhoe = false) => {
    let d;
    try {
      d = await api("/ket-noi");
    } catch (e) {
      goc.innerHTML = `<p class="empty">Không tải được Tích hợp hệ thống ngoài: ${esc(e.message)}</p>`;
      return;
    }
    if (typeof d.dia_chi_cong_khai === "string") PUBLIC_BASE = d.dia_chi_cong_khai;
    state.knttKenh = { theoKenh: Object.fromEntries(d.kenh.map((p) => [p.ma, p])) };
    state.knttTk = Object.fromEntries(d.kenh.flatMap((p) => p.tai_khoan.map((t) => [t.id, t])));
    goc.innerHTML = `<section class="panel knh-th">
      <h2 class="panel__head kntt-dau-panel">
        <span class="kntt-dau-panel__trai">Tích hợp hệ thống ngoài
          ${knttTip("Giải thích Tích hợp hệ thống ngoài",
            '<span class="sla-tip__y"><b>Kết nối</b> phản ánh tình trạng cấu hình và kết quả kiểm tra gần nhất; <b>Sử dụng</b> phản ánh dịch vụ đang được kích hoạt trong nghiệp vụ — hai trạng thái này độc lập nhau.</span>'
            + '<span class="sla-tip__y">Bấm vào từng dịch vụ để mở cấu hình. Bí mật được mã hóa trong CSDL và không hiển thị lại đầy đủ.</span>')}
          ${d.vault_san_sang ? "" : '<span class="tag tag--halt">Chưa bật mã hoá bí mật — chỉ xem được</span>'}
        </span>
        <button type="button" class="btn btn--sm btn--ghost" data-kntt-tai-lai="1">Tải lại</button>
      </h2>
      ${knttTongQuanVanHanh(d.van_hanh)}
      <div class="knh-dv-ds">${d.dich_vu.map((dv) => knttTheDichVu(dv, d.vault_san_sang, "tich_hop")).join("")}</div>
    </section>`;
    /* Thiết lập nền tảng (KN-02.2): vẽ 3 nhóm cấu hình có thể sửa ngay trong khu
     * vực Kênh giao tiếp khách hàng cho tài khoản có quyền cau_hinh.sua. */
    if (Array.isArray(d.nen_tang) && d.nen_tang.length) {
      if (!$("#kn-tlnt-forms") && typeof knCapNhatThietLapNenTang === "function") {
        knCapNhatThietLapNenTang(state.knDieuKien || []);
      }
      const ntEl = $("#kn-tlnt-forms");
      if (ntEl) {
        ntEl.innerHTML = `${d.vault_san_sang ? "" : '<p class="knh-thieu"><b>Chưa bật mã hoá bí mật</b> — chỉ xem được trạng thái, chưa thể lưu vào CSDL.</p>'}
          <div class="knh-dv-ds">${d.nen_tang.map((dv) => knttTheDichVu(dv, d.vault_san_sang, "nen_tang")).join("")}</div>`;
        ntEl.hidden = false;
        const docEl = $("#kn-tlnt-doc");
        if (docEl) docEl.hidden = true;
        knttGanSuKien(ntEl, () => napLai(true), "nen_tang");
      }
    }
    knVe($("#kn-kenh-cu"), knttKenhCu(d.kenh.filter((p) => p.ke_thua && p.tai_khoan.length)));
    if (lamMoiSucKhoe && coQuyen("kenh.doc") && typeof loadSucKhoeKenh === "function") {
      await loadSucKhoeKenh();
    }
    // Dòng tài khoản ở khu vực Kênh nhận thêm khả năng nền tảng và webhook.
    if (coQuyen("kenh.doc")) loadKetNoi().catch((e) => console.warn("Không vẽ lại được danh sách kênh:", e));
  };
  knttGanSuKien(goc, () => napLai(true), "tich_hop");
  await napLai(false);
}

window.GAN_TAB["cc-ket-noi"] = (el) => ganKetNoiTichHop(el);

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

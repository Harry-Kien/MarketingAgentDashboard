/* ---------------- WP-CM-07: Bộ lọc Popover, Phân loại lỗi ERPNext, Quản lý Modal & Danh mục ----------------
 *
 * Dùng chung cho `29a-san-pham-danh-sach.js` và `30-khuyen-mai.js`:
 * - `window.spTaoFilterPopover`: Popover lọc nhiều điều kiện bằng checkbox (Tất cả / Đặt lại / Áp dụng).
 * - `window.spVePhanTrang`: Thanh phân trang đồng nhất `.dh-pager`.
 * - `window.spPhanTichLoiERP` & `window.spVeKhungLoiERP`: Phân biệt 6 nhóm lỗi tích hợp ERPNext (Mục 6.3).
 * - `window.spMoModalLop` & `window.spDongModalLop`: Ngăn xếp Modal có focus trap và phím Escape theo thứ tự lớp.
 * - `window.spMoModalDanhMuc`: Modal 2 cột quản lý danh mục sản phẩm (`Item Group`).
 */

(function () {
  const _dsPopoverDangMo = new Set();
  const _nganXepModal = [];

  const SELECTOR_FOCUS = [
    'a[href]:not([disabled])',
    'button:not([disabled]):not([hidden])',
    'input:not([disabled]):not([type="hidden"]):not([hidden])',
    'select:not([disabled]):not([hidden])',
    'textarea:not([disabled]):not([hidden])',
    '[tabindex]:not([tabindex="-1"]):not([disabled])',
  ].join(",");

  document.addEventListener("mousedown", (e) => {
    for (const pop of _dsPopoverDangMo) {
      if (!pop.nutEl?.contains(e.target) && !pop.popEl?.contains(e.target)) {
        pop.dong(false);
      }
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (_dsPopoverDangMo.size > 0) {
        e.stopPropagation();
        for (const pop of [..._dsPopoverDangMo]) {
          pop.dong(true);
        }
        return;
      }
      // Nhường hộp xác nhận chung `#congHoi` nếu đang mở trên cùng
      const hopHoi = document.getElementById("congHoi");
      if (hopHoi && !hopHoi.classList.contains("is-off")) return;

      const dinh = _nganXepModal[_nganXepModal.length - 1];
      if (!dinh || dinh.el.classList.contains("is-off")) return;
      if (typeof dinh.truocKhiEscape === "function" && dinh.truocKhiEscape() === true) {
        e.preventDefault();
        return;
      }
      e.preventDefault();
      window.spDongModalLop(dinh.el, true);
      return;
    }

    if (e.key === "Tab" && _nganXepModal.length > 0) {
      const hopHoi = document.getElementById("congHoi");
      if (hopHoi && !hopHoi.classList.contains("is-off")) return;
      const dinh = _nganXepModal[_nganXepModal.length - 1];
      if (!dinh || dinh.el.classList.contains("is-off")) return;
      const ds = [...dinh.el.querySelectorAll(SELECTOR_FOCUS)].filter(
        (pt) => pt.offsetParent !== null || pt === document.activeElement
      );
      if (!ds.length) return;
      const dau = ds[0];
      const cuoi = ds[ds.length - 1];
      if (e.shiftKey && (document.activeElement === dau || !dinh.el.contains(document.activeElement))) {
        e.preventDefault();
        cuoi.focus();
      } else if (!e.shiftKey && document.activeElement === cuoi) {
        e.preventDefault();
        dau.focus();
      }
    }
  });

  window.spMoModalLop = function spMoModalLop(el, { triggerEl = null, onClose = null, truocKhiEscape = null } = {}) {
    if (!el) return;
    const cuIdx = _nganXepModal.findIndex((m) => m.el === el);
    const triggerGoc = triggerEl || (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    if (cuIdx >= 0) _nganXepModal.splice(cuIdx, 1);
    _nganXepModal.push({ el, triggerEl: triggerGoc, onClose, truocKhiEscape });
    el.classList.remove("is-off");
    setTimeout(() => {
      if (el.classList.contains("is-off")) return;
      const uuTien = el.querySelector("[data-sp-focus-dau]")
        || el.querySelector('input:not([disabled]):not([type="hidden"]):not([type="checkbox"]), select:not([disabled]), textarea:not([disabled])')
        || el.querySelector(SELECTOR_FOCUS);
      uuTien?.focus();
    }, 0);
  };

  window.spDongModalLop = function spDongModalLop(el, traFocus = false) {
    if (!el) return;
    el.classList.add("is-off");
    const idx = _nganXepModal.findIndex((m) => m.el === el);
    let muc = null;
    if (idx >= 0) {
      [muc] = _nganXepModal.splice(idx, 1);
    }
    if (muc && typeof muc.onClose === "function") {
      muc.onClose();
    }
    if (traFocus && muc?.triggerEl && muc.triggerEl.isConnected) {
      setTimeout(() => muc.triggerEl.focus(), 0);
    }
  };

  /* Mã máy chủ trả (503) khi cửa hàng chạy bằng danh mục nội bộ — `ERP_LOAI=tep`,
   * tức CẤU HÌNH XUẤT XƯỞNG (agent/erp/cong.py). Máy chủ cố ý cấm lui về tệp
   * cho nghiệp vụ quản trị sản phẩm/khuyến mãi; luật ấy giữ nguyên. Nhưng với
   * chủ cửa hàng thì đây không phải sự cố: họ chưa nối ERPNext, thế thôi. Hiện
   * khối đỏ "cấm fallback sang data/catalog.json" ngay ở lần mở đầu tiên là dạy
   * người ta rằng màn này hỏng — trong khi tab Kho vẫn hiện đủ hàng.
   *
   * Rẽ theo MÃ, không theo `nhom_loi_ui` hay câu chữ: ERPNext rớt mạng cũng
   * thuộc nhóm `mat_ket_noi`, và đó là lỗi thật phải hiện đỏ. */
  const MA_CHUA_NOI_ERP = "LEGACY_CATALOG_FALLBACK_FORBIDDEN";

  /* ---------------- Phân tích & hiển thị chuẩn 6 nhóm lỗi tích hợp ERPNext (Mục 6.3) ---------------- */
  window.spPhanTichLoiERP = function spPhanTichLoiERP(err) {
    const ct = (err && typeof err.chi_tiet === "object" && err.chi_tiet) ? err.chi_tiet : {};
    if (String(ct.ma_loi || "") === MA_CHUA_NOI_ERP) {
      /* Ba câu này còn đi vào `title` của nút Thêm/Tạo bị khoá và hộp lỗi của
         các modal, nên cũng phải là câu cho chủ cửa hàng đọc. */
      return {
        nhom: "chua_noi_erp",
        chuaNoiErp: true,
        tieuDe: "Quản lý sản phẩm và khuyến mãi cần kết nối ERPNext",
        thongDiep: "Cửa hàng đang dùng danh mục nội bộ nên chưa thêm, sửa sản phẩm hay tạo khuyến mãi tại đây được. "
          + "Hàng đang bán và tồn kho vẫn xem được ở màn Kho.",
        huongDan: "Muốn quản lý tại đây: nối ERPNext ở Cài đặt & Quản trị → Cấu hình chung → Kết nối & Tích hợp → "
          + "Tích hợp hệ thống ngoài. Thẻ ERPNext ở đó ghi rõ việc còn lại để ERPNext thành nguồn dữ liệu.",
        choPhepGhi: false,
        muc: "trong",
      };
    }
    const msgGoc = String(ct.thong_diep || err?.message || "Đã xảy ra lỗi khi xử lý yêu cầu.").trim();
    const vbThuong = msgGoc.toLowerCase();
    let nhom = String(ct.nhom_loi_ui || "").trim();

    if (!nhom) {
      if (
        vbThuong.includes("cskh_commerce") &&
        (vbThuong.includes("chưa cài đặt") || vbThuong.includes("not installed") || vbThuong.includes("no module named"))
      ) {
        nhom = "thieu_custom_app";
      } else if (
        vbThuong.includes("trường không được phép trong truy vấn") ||
        vbThuong.includes("field not permitted in query") ||
        vbThuong.includes("unknown column")
      ) {
        nhom = "schema_chua_san_sang";
      } else if (err?.ma === 403 || vbThuong.includes("thiếu quyền") || vbThuong.includes("permission")) {
        nhom = "thieu_quyen_truy_cap";
      } else if (err?.ma === 422 || err?.ma === 400) {
        nhom = "du_lieu_khong_hop_le";
      } else if (err?.ma === 504 || ct.ket_qua_chua_xac_dinh) {
        nhom = "chua_xac_dinh_timeout";
      } else if (vbThuong.includes("kết nối") || vbThuong.includes("connecterror") || err?.ma === 503) {
        nhom = "mat_ket_noi";
      } else {
        nhom = "loi_he_thong";
      }
    }

    const BANG_MAC_DINH = {
      mat_ket_noi: {
        tieuDe: "Chưa kết nối hoặc mất kết nối tới ERPNext",
        huongDan: "Kiểm tra máy chủ ERPNext đang hoạt động và cấu hình địa chỉ kết nối hợp lệ.",
        choPhepGhi: false,
        muc: "do",
      },
      thieu_custom_app: {
        tieuDe: "Môi trường ERPNext chưa cài đặt ứng dụng thương mại",
        huongDan: "Máy chủ ERPNext hiện tại chưa cài ứng dụng cskh_commerce nên các thao tác thêm/sửa đã tạm khóa. Để nghiệm thu, vui lòng mở phiên Dashboard thử nghiệm kết nối tới ERPNext sandbox (cổng 8081).",
        choPhepGhi: false,
        muc: "vang",
      },
      schema_chua_san_sang: {
        tieuDe: "Cấu trúc dữ liệu trên ERPNext chưa sẵn sàng",
        huongDan: "Môi trường ERPNext đang kết nối thiếu bảng hoặc trường dữ liệu cần thiết; các thao tác ghi đã tạm khóa.",
        choPhepGhi: false,
        muc: "vang",
      },
      thieu_quyen_truy_cap: {
        tieuDe: "Thiếu quyền truy cập tài nguyên ERPNext",
        huongDan: "Tài khoản tích hợp hiện tại chưa được cấp đủ quyền thực hiện thao tác này.",
        choPhepGhi: false,
        muc: "do",
      },
      du_lieu_khong_hop_le: {
        tieuDe: "Điều kiện lọc hoặc dữ liệu đầu vào chưa hợp lệ",
        huongDan: "",
        choPhepGhi: true,
        muc: "do",
      },
      chua_xac_dinh_timeout: {
        tieuDe: "Quá thời gian chờ phản hồi từ ERPNext",
        huongDan: "Vui lòng đối soát trạng thái trước khi gửi lại để tránh tạo trùng dữ liệu.",
        choPhepGhi: true,
        muc: "vang",
      },
      xung_dot_trang_thai: {
        tieuDe: "Dữ liệu vừa được cập nhật từ phiên khác",
        huongDan: "Vui lòng tải lại dữ liệu mới nhất trước khi thực hiện lại.",
        choPhepGhi: true,
        muc: "vang",
      },
      loi_he_thong: {
        tieuDe: "Máy chủ ERPNext gặp lỗi hệ thống khi xử lý",
        huongDan: "Vui lòng thử tải lại sau ít giây hoặc kiểm tra nhật ký máy chủ ERPNext.",
        choPhepGhi: true,
        muc: "do",
      },
    };

    const mau = BANG_MAC_DINH[nhom] || BANG_MAC_DINH.loi_he_thong;
    return {
      nhom,
      tieuDe: String(ct.tieu_de_loi || mau.tieuDe),
      thongDiep: msgGoc,
      huongDan: String(ct.huong_dan !== undefined ? ct.huong_dan : mau.huongDan),
      choPhepGhi: typeof ct.cho_phep_ghi === "boolean" ? ct.cho_phep_ghi : mau.choPhepGhi,
      muc: mau.muc,
    };
  };

  window.spVeKhungLoiERP = function spVeKhungLoiERP(thongTinLoi, nutThuLaiAttr) {
    if (thongTinLoi.chuaNoiErp) {
      /* Nút dẫn đường chỉ hiện khi người này vào được đích: mời bấm rồi báo
         "không có quyền" là một ngõ cụt nữa. Câu chữ thì luôn hiện — người
         không có quyền vẫn cần biết phải nhờ ai làm gì. */
      const thayKho = typeof manDuocThay !== "function" || manDuocThay("kho");
      const thayKetNoi = typeof tabDuocThay !== "function" || tabDuocThay("cc-ket-noi");
      return `
      <div class="dh-empty sp-chua-noi" role="status">
        <b class="sp-chua-noi__tieu-de">${esc(thongTinLoi.tieuDe)}</b>
        <p class="sp-chua-noi__y">${esc(thongTinLoi.thongDiep)}</p>
        <p class="sp-chua-noi__y">${esc(thongTinLoi.huongDan)}</p>
        <div class="sp-chua-noi__nut">
          ${thayKho ? '<button type="button" class="btn btn--sm btn--primary" data-sp-di-toi="kho">Xem hàng ở màn Kho</button>' : ""}
          ${thayKetNoi ? '<button type="button" class="btn btn--sm" data-sp-di-toi="erpnext">Mở Tích hợp hệ thống ngoài</button>' : ""}
          <button type="button" class="btn btn--sm btn--ghost" ${nutThuLaiAttr}="1">Thử tải lại</button>
        </div>
      </div>`;
    }
    const lop = thongTinLoi.muc === "vang" ? "sp-canh-bao--vang" : "sp-canh-bao--do";
    return `
      <div class="dh-empty">
        <div class="sp-canh-bao ${lop} sp-loi-khung" role="alert">
          <b>${esc(thongTinLoi.tieuDe)}</b>
          <span>${esc(thongTinLoi.thongDiep)}</span>
          ${thongTinLoi.huongDan ? `<span class="sp-loi-khung__phu">${esc(thongTinLoi.huongDan)}</span>` : ""}
        </div>
        <div><button type="button" class="btn btn--sm btn--primary" ${nutThuLaiAttr}="1">Thử tải lại</button></div>
      </div>`;
  };

  /* Hai nút dẫn đường của trạng thái "chưa nối ERPNext". Bắt ở document vì
     khung này được vẽ lại bằng innerHTML ở cả tab Danh sách lẫn Khuyến mãi. */
  document.addEventListener("click", (e) => {
    const nut = e.target.closest?.("[data-sp-di-toi]");
    if (!nut) return;
    if (nut.dataset.spDiToi === "kho") {
      doiMan("kho");
    } else if (nut.dataset.spDiToi === "erpnext") {
      /* Thẻ ERPNext nằm ở khu "Tích hợp hệ thống ngoài" của tab Kết nối; tab
         ấy nhớ khu vực lần trước, nên phải chọn lại khu cho đúng. */
      if (doiMan("cc-ket-noi") && typeof knChonPhan === "function") knChonPhan("tich-hop");
    }
  });

  /* ---------------- Filter Popover nhiều tiêu chí ---------------- */
  window.spTaoFilterPopover = function spTaoFilterPopover({
    nutEl,
    popEl,
    demEl,
    layNhom,
    layGiaTri,
    onApply,
    accordion = false,
  }) {
    let nhap = {};
    let dangMoPop = false;
    const moAccordion = new Set();

    function saoChep(nguon) {
      const kq = {};
      for (const [k, ds] of Object.entries(nguon || {})) {
        if (Array.isArray(ds) && ds.length) kq[k] = [...ds];
      }
      return kq;
    }

    function capNhatHuyHieu(giaTri) {
      if (!demEl) return;
      let tong = 0;
      for (const ds of Object.values(giaTri || {})) {
        if (Array.isArray(ds)) tong += ds.length;
      }
      demEl.textContent = String(tong);
      demEl.hidden = tong === 0;
      nutEl?.classList.toggle("is-on", tong > 0);
    }

    function veNoiDung() {
      const cacNhom = (typeof layNhom === "function" ? layNhom() : []) || [];
      if (accordion && moAccordion.size === 0 && cacNhom.length > 0) {
        for (let i = 0; i < cacNhom.length; i += 1) {
          const k = cacNhom[i].key;
          if (i === 0 || (Array.isArray(nhap[k]) && nhap[k].length > 0)) {
            moAccordion.add(k);
          }
        }
      }
      const htmlNhom = cacNhom.map((nh) => {
        const tap = new Set(nhap[nh.key] || []);
        const tatCa = tap.size === 0;
        const dsMuc = (nh.options || []).map((opt) => {
          const daChon = tap.has(String(opt.value));
          return `<label class="sp-loc-muc">
            <input type="checkbox" data-sp-loc-nhom="${esc(nh.key)}" data-sp-loc-val="${esc(opt.value)}"${daChon ? " checked" : ""}>
            <span>${esc(opt.label)}</span>
          </label>`;
        }).join("");
        if (accordion) {
          const dangMoNhom = moAccordion.has(nh.key);
          const demNhom = tap.size > 0 ? `<span class="kho-acc-dem">${tap.size}</span>` : "";
          return `<div class="sp-loc-nhom kho-loc-acc${dangMoNhom ? " is-open" : ""}" role="group" aria-label="${esc(nh.label)}">
            <button type="button" class="kho-loc-acc__dau" data-sp-loc-acc="${esc(nh.key)}" aria-expanded="${dangMoNhom ? "true" : "false"}">
              <span class="kho-loc-acc__ten">${esc(nh.label)} ${demNhom}</span>
              <span class="kho-loc-acc__mui" aria-hidden="true">▸</span>
            </button>
            <div class="kho-loc-acc__than"${dangMoNhom ? "" : " hidden"}>
              <label class="sp-loc-nhom__tat-ca kho-loc-acc__all">
                <input type="checkbox" data-sp-loc-all="${esc(nh.key)}"${tatCa ? " checked" : ""}>
                <span>Tất cả</span>
              </label>
              <div class="sp-loc-ds">${dsMuc || '<span class="hint">Chưa có dữ liệu lựa chọn</span>'}</div>
            </div>
          </div>`;
        }
        return `<div class="sp-loc-nhom" role="group" aria-label="${esc(nh.label)}">
          <div class="sp-loc-nhom__dau">
            <span>${esc(nh.label)}</span>
            <label class="sp-loc-nhom__tat-ca">
              <input type="checkbox" data-sp-loc-all="${esc(nh.key)}"${tatCa ? " checked" : ""}>
              <span>Tất cả</span>
            </label>
          </div>
          <div class="sp-loc-ds">${dsMuc || '<span class="hint">Chưa có dữ liệu lựa chọn</span>'}</div>
        </div>`;
      }).join("");

      popEl.innerHTML = `
        <div class="sp-loc-than">${htmlNhom}</div>
        <div class="nhan-loc__chan">
          <button type="button" class="btn btn--sm btn--ghost" data-sp-loc-reset="1">Đặt lại</button>
          <button type="button" class="btn btn--sm btn--primary" data-sp-loc-apply="1">Áp dụng</button>
        </div>`;
    }

    const doiTuong = {
      nutEl,
      popEl,
      dong(traFocus = false) {
        if (!dangMoPop && popEl.hidden) return;
        popEl.hidden = true;
        dangMoPop = false;
        _dsPopoverDangMo.delete(doiTuong);
        nutEl?.setAttribute("aria-expanded", "false");
        if (traFocus && nutEl) nutEl.focus();
      },
      capNhatHuyHieu,
    };

    function mo() {
      for (const khac of [..._dsPopoverDangMo]) {
        if (khac !== doiTuong) khac.dong(false);
      }
      nhap = saoChep(typeof layGiaTri === "function" ? layGiaTri() : {});
      veNoiDung();
      popEl.hidden = false;
      dangMoPop = true;
      _dsPopoverDangMo.add(doiTuong);
      nutEl?.setAttribute("aria-expanded", "true");
      const oDau = popEl.querySelector("input, button");
      if (oDau) setTimeout(() => oDau.focus(), 0);
    }

    nutEl?.addEventListener("click", (e) => {
      e.stopPropagation();
      if (dangMoPop) doiTuong.dong(false);
      else mo();
    });

    popEl?.addEventListener("change", (e) => {
      const oAll = e.target.closest("[data-sp-loc-all]");
      if (oAll) {
        const k = oAll.dataset.spLocAll;
        if (oAll.checked) {
          delete nhap[k];
          veNoiDung();
        } else {
          oAll.checked = true;
        }
        return;
      }
      const oMuc = e.target.closest("[data-sp-loc-nhom]");
      if (oMuc) {
        const k = oMuc.dataset.spLocNhom;
        const val = oMuc.dataset.spLocVal;
        const tap = new Set(nhap[k] || []);
        if (oMuc.checked) tap.add(val);
        else tap.delete(val);
        if (tap.size) nhap[k] = [...tap];
        else delete nhap[k];
        const allInput = popEl.querySelector(`[data-sp-loc-all="${CSS.escape(k)}"]`);
        if (allInput) allInput.checked = tap.size === 0;
        if (accordion) {
          const nutAcc = popEl.querySelector(`[data-sp-loc-acc="${CSS.escape(k)}"] .kho-loc-acc__ten`);
          if (nutAcc) {
            const cacNhom = (typeof layNhom === "function" ? layNhom() : []) || [];
            const nh = cacNhom.find((x) => x.key === k);
            const tenNhom = nh ? nh.label : k;
            nutAcc.innerHTML = `${esc(tenNhom)} ${tap.size > 0 ? `<span class="kho-acc-dem">${tap.size}</span>` : ""}`;
          }
        }
      }
    });

    popEl?.addEventListener("click", (e) => {
      const nutAcc = e.target.closest("[data-sp-loc-acc]");
      if (nutAcc) {
        const k = nutAcc.dataset.spLocAcc;
        const hop = nutAcc.closest(".kho-loc-acc");
        const than = hop?.querySelector(".kho-loc-acc__than");
        const moMoi = !moAccordion.has(k);
        if (moMoi) moAccordion.add(k);
        else moAccordion.delete(k);
        hop?.classList.toggle("is-open", moMoi);
        nutAcc.setAttribute("aria-expanded", moMoi ? "true" : "false");
        if (than) than.hidden = !moMoi;
        return;
      }
      if (e.target.closest("[data-sp-loc-reset]")) {
        nhap = {};
        capNhatHuyHieu({});
        doiTuong.dong(true);
        if (typeof onApply === "function") onApply({});
        return;
      }
      if (e.target.closest("[data-sp-loc-apply]")) {
        const kq = saoChep(nhap);
        capNhatHuyHieu(kq);
        doiTuong.dong(true);
        if (typeof onApply === "function") onApply(kq);
      }
    });

    capNhatHuyHieu(typeof layGiaTri === "function" ? layGiaTri() : {});
    return doiTuong;
  };

  window.spVePhanTrang = function spVePhanTrang(el, { page, pageSize, total, attr }) {
    if (!el) return;
    if (!total || total <= 0) {
      el.hidden = true;
      el.innerHTML = "";
      return;
    }
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    const tu = (page - 1) * pageSize + 1;
    const den = Math.min(total, page * pageSize);
    el.hidden = false;
    const nut = [];
    if (totalPages > 1) {
      nut.push(`<button type="button" class="btn btn--sm btn--ghost" ${attr}="${page - 1}"${page <= 1 ? " disabled" : ""}>← Trước</button>`);
      const batDau = Math.max(1, page - 2);
      const ketThuc = Math.min(totalPages, batDau + 4);
      for (let p = batDau; p <= ketThuc; p += 1) {
        nut.push(`<button type="button" class="btn btn--sm ${p === page ? "btn--primary" : "btn--ghost"}" ${attr}="${p}">${p}</button>`);
      }
      nut.push(`<button type="button" class="btn btn--sm btn--ghost" ${attr}="${page + 1}"${page >= totalPages ? " disabled" : ""}>Sau →</button>`);
    }
    el.innerHTML = `
      <span>Hiển thị <b>${num(tu)}–${num(den)}</b> / <b>${num(total)}</b> bản ghi</span>
      <div class="dh-pager__nav">${nut.join("")}</div>`;
  };

  /* ---------------- Modal Quản lý cây Danh mục sản phẩm 2 cột (Mục 5) ---------------- */
  let modalDmEl = null;
  const dmState = {
    cay: [],
    phang: [],
    thuGon: new Set(),
    cheDo: "them",
    dangSuaName: "",
    parentMacDinh: "",
    onUpdated: null,
  };

  const ICON_CHEVRON_MO = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>`;
  const ICON_CHEVRON_DONG = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>`;

  function dmTapConChau(tenGoc) {
    const kq = new Set([tenGoc]);
    let thayDoi = true;
    while (thayDoi) {
      thayDoi = false;
      for (const n of dmState.phang) {
        const ten = String(n.name || "");
        const cha = String(n.parent_item_group || "");
        if (ten && cha && kq.has(cha) && !kq.has(ten)) {
          kq.add(ten);
          thayDoi = true;
        }
      }
    }
    return kq;
  }

  function dmVeCayNut(dsNut) {
    if (!dsNut || !dsNut.length) {
      return '<p class="empty">Chưa có danh mục nào.</p>';
    }
    const coSua = coQuyen("san_pham.sua");
    return dsNut.map((nut) => {
      const ten = String(nut.name || "");
      const laNhom = Boolean(Number(nut.is_group || 0) === 1);
      const con = Array.isArray(nut.children) ? nut.children : [];
      const dangThu = dmState.thuGon.has(ten);
      const dangChon = dmState.cheDo === "sua" && dmState.dangSuaName === ten;
      const nutMo = con.length
        ? `<button type="button" class="sp-dm-toggle" data-dm-toggle="${esc(ten)}" aria-expanded="${!dangThu}" title="${dangThu ? "Mở rộng danh mục con" : "Thu gọn danh mục con"}" aria-label="${dangThu ? "Mở rộng" : "Thu gọn"} ${esc(nut.item_group_name || ten)}">${dangThu ? ICON_CHEVRON_DONG : ICON_CHEVRON_MO}</button>`
        : `<span class="sp-dm-toggle--trong" aria-hidden="true">•</span>`;
      const nhanLoai = laNhom
        ? '<span class="sp-dm-nhan-loai">Nhóm</span>'
        : "";
      const hanhDong = coSua
        ? `<div class="sp-dm-hanh-dong">
            ${laNhom ? `<button type="button" class="sp-dm-nut-nho" data-dm-them-con="${esc(ten)}" title="Thêm danh mục con">+ Con</button>` : ""}
            ${nut.parent_item_group ? `<button type="button" class="sp-dm-nut-nho" data-dm-chon-sua="${esc(ten)}" title="Chỉnh sửa danh mục">Sửa</button>` : ""}
          </div>`
        : "";
      return `<div>
        <div class="sp-dm-dong${laNhom ? " is-nhom" : ""}${dangChon ? " is-on" : ""}">
          <div class="sp-dm-nut-cha">
            ${nutMo}
            <span class="sp-dm-ten" title="${esc(nut.item_group_name || ten)}">${esc(nut.item_group_name || ten)}</span>
            ${nhanLoai}
          </div>
          ${hanhDong}
        </div>
        ${con.length && !dangThu ? `<div class="sp-dm-con">${dmVeCayNut(con)}</div>` : ""}
      </div>`;
    }).join("");
  }

  function dmVeForm(loiHienTai = "") {
    if (!modalDmEl) return;
    const cayBox = modalDmEl.querySelector(".sp-dm-cay");
    const formBox = modalDmEl.querySelector(".sp-dm-form");
    if (cayBox) cayBox.innerHTML = dmVeCayNut(dmState.cay);
    if (!formBox) return;

    if (!coQuyen("san_pham.sua")) {
      formBox.innerHTML = `<p class="empty">Tài khoản hiện chỉ có quyền xem cây danh mục.</p>`;
      return;
    }

    const nhomChaHopLe = dmState.phang.filter((n) => Number(n.is_group || 0) === 1);
    const camChon = dmState.cheDo === "sua" && dmState.dangSuaName
      ? dmTapConChau(dmState.dangSuaName)
      : new Set();
    const banGhiSua = dmState.cheDo === "sua"
      ? dmState.phang.find((x) => x.name === dmState.dangSuaName)
      : null;

    const chaHienTai = banGhiSua
      ? String(banGhiSua.parent_item_group || "")
      : (dmState.parentMacDinh || (nhomChaHopLe[0] ? String(nhomChaHopLe[0].name) : ""));
    const laNhomHienTai = banGhiSua ? Number(banGhiSua.is_group || 0) === 1 : false;
    const coCon = banGhiSua
      ? dmState.phang.some((x) => String(x.parent_item_group || "") === banGhiSua.name)
      : false;

    const optionsCha = nhomChaHopLe.map((n) => {
      const val = String(n.name || "");
      const biCam = camChon.has(val);
      return `<option value="${esc(val)}"${val === chaHienTai ? " selected" : ""}${biCam ? " disabled" : ""}>${esc(n.item_group_name || val)}${biCam ? " (không hợp lệ)" : ""}</option>`;
    }).join("");

    formBox.innerHTML = `
      <div class="sp-dm-form__dau">
        <h3 class="sp-dm-form__tieu-de">${dmState.cheDo === "sua" ? `Chỉnh sửa: ${esc(dmState.dangSuaName)}` : "Thêm danh mục mới"}</h3>
        ${dmState.cheDo === "sua" ? '<button type="button" class="btn btn--sm btn--ghost" data-dm-them-goc="1">+ Thêm mới</button>' : ""}
      </div>
      ${loiHienTai ? `<div class="sp-canh-bao sp-canh-bao--do" role="alert">${esc(loiHienTai)}</div>` : ""}
      <label class="field">
        <span>Tên danh mục ${dmState.cheDo === "them" ? "*" : ""}</span>
        <input name="item_group_name" data-sp-focus-dau="1" value="${esc(banGhiSua ? (banGhiSua.item_group_name || banGhiSua.name) : "")}" ${dmState.cheDo === "sua" ? "disabled" : "required"} maxlength="140" placeholder="Ví dụ: Tinh chất phục hồi">
      </label>
      ${dmState.cheDo === "sua" ? '<p class="hint" style="margin:0">Tên danh mục là mã định danh gốc nên không đổi tên trực tiếp; bạn có thể chuyển danh mục cha hoặc đổi loại nhóm.</p>' : ""}
      <label class="field">
        <span>Thuộc danh mục cha *</span>
        <select name="parent_item_group" required>${optionsCha}</select>
      </label>
      <label class="km-dk-check">
        <input type="checkbox" name="is_group" value="1"${laNhomHienTai ? " checked" : ""}${coCon ? " disabled" : ""}>
        <span>Là danh mục nhóm (chứa danh mục con)${coCon ? " — đang có mục con" : ""}</span>
      </label>
      <div class="sp-toolbar__phai" style="margin-top:auto;justify-content:flex-end">
        <button type="submit" class="btn btn--sm btn--primary">${dmState.cheDo === "sua" ? "Lưu thay đổi" : "Tạo danh mục"}</button>
      </div>`;
  }

  async function dmTaiCay() {
    const kq = await api("/san-pham-quan-tri/danh-muc/cay");
    dmState.phang = kq.item_groups || [];
    dmState.cay = kq.tree || [];
    if (!dmState.parentMacDinh && dmState.cay.length) {
      dmState.parentMacDinh = String(dmState.cay[0].name || "");
    }
    dmVeForm("");
  }

  function dmDamBaoModal() {
    if (modalDmEl) return modalDmEl;
    const div = document.createElement("div");
    div.id = "spModalDanhMuc";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--dm is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Quản lý danh mục sản phẩm");
    div.innerHTML = `
      <form class="cong__form">
        <div class="sp-modal__dau">
          <div>
            <h2 class="sp-modal__tieu-de">Quản lý danh mục sản phẩm</h2>
            <p class="sp-modal__phu">Phân nhóm sản phẩm và phạm vi áp dụng chương trình khuyến mãi</p>
          </div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-dm-dong="1" aria-label="Đóng hộp thoại">✕</button>
        </div>
        <div class="sp-dm-bo">
          <div class="sp-dm-cay"><p class="empty">Đang tải danh mục…</p></div>
          <div class="sp-dm-form"></div>
        </div>
      </form>`;
    document.body.append(div);
    modalDmEl = div;

    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-dm-dong]")) {
        window.spDongModalLop(div, true);
        return;
      }
      const btnToggle = e.target.closest("[data-dm-toggle]");
      if (btnToggle) {
        const ten = btnToggle.dataset.dmToggle;
        if (dmState.thuGon.has(ten)) dmState.thuGon.delete(ten);
        else dmState.thuGon.add(ten);
        const cayBox = div.querySelector(".sp-dm-cay");
        if (cayBox) cayBox.innerHTML = dmVeCayNut(dmState.cay);
        return;
      }
      if (e.target.closest("[data-dm-them-goc]")) {
        dmState.cheDo = "them";
        dmState.dangSuaName = "";
        dmVeForm("");
        div.querySelector('input[name="item_group_name"]')?.focus();
        return;
      }
      const btnThemCon = e.target.closest("[data-dm-them-con]");
      if (btnThemCon) {
        dmState.cheDo = "them";
        dmState.dangSuaName = "";
        dmState.parentMacDinh = btnThemCon.dataset.dmThemCon;
        dmVeForm("");
        div.querySelector('input[name="item_group_name"]')?.focus();
        return;
      }
      const btnSua = e.target.closest("[data-dm-chon-sua]");
      if (btnSua) {
        dmState.cheDo = "sua";
        dmState.dangSuaName = btnSua.dataset.dmChonSua;
        dmVeForm("");
      }
    });

    div.querySelector("form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const form = e.currentTarget;
      const nutLuu = form.querySelector('button[type="submit"]');
      const parentVal = form.querySelector('select[name="parent_item_group"]')?.value || "";
      const cbGroup = form.querySelector('input[name="is_group"]');
      const isGroupVal = Boolean(cbGroup && cbGroup.checked);
      if (nutLuu) nutLuu.disabled = true;
      try {
        let tenVuaLuu = "";
        if (dmState.cheDo === "them") {
          const tenMoi = (form.querySelector('input[name="item_group_name"]')?.value || "").trim();
          if (!tenMoi) {
            dmVeForm("Vui lòng nhập tên danh mục.");
            return;
          }
          const kq = await api("/san-pham-quan-tri/danh-muc", {
            method: "POST",
            body: JSON.stringify({
              item_group_name: tenMoi,
              parent_item_group: parentVal,
              is_group: isGroupVal,
            }),
          });
          dmState.phang = kq.item_groups || [];
          dmState.cay = kq.tree || [];
          tenVuaLuu = String(kq.category?.name || tenMoi);
          toast(`Đã tạo danh mục "${tenMoi}".`);
          dmVeForm("");
        } else {
          const kq = await api(`/san-pham-quan-tri/danh-muc/${encodeURIComponent(dmState.dangSuaName)}`, {
            method: "PUT",
            body: JSON.stringify({
              parent_item_group: parentVal,
              is_group: isGroupVal,
            }),
          });
          dmState.phang = kq.item_groups || [];
          dmState.cay = kq.tree || [];
          toast(`Đã cập nhật danh mục "${dmState.dangSuaName}".`);
          dmVeForm("");
        }
        if (typeof dmState.onUpdated === "function") {
          await dmState.onUpdated(dmState.phang, dmState.cay, tenVuaLuu);
        }
      } catch (err) {
        const errBox = form.querySelector(".sp-canh-bao--do");
        if (errBox) {
          errBox.textContent = err.message || "Không thể lưu danh mục.";
        } else {
          const d = document.createElement("div");
          d.className = "sp-canh-bao sp-canh-bao--do";
          d.setAttribute("role", "alert");
          d.textContent = err.message || "Không thể lưu danh mục.";
          form.querySelector(".sp-dm-form")?.prepend(d);
        }
      } finally {
        if (nutLuu) nutLuu.disabled = false;
      }
    });

    return div;
  }

  window.spMoModalDanhMuc = async function spMoModalDanhMuc(onUpdated, triggerEl = null) {
    const modal = dmDamBaoModal();
    dmState.cheDo = "them";
    dmState.dangSuaName = "";
    dmState.onUpdated = onUpdated;
    window.spMoModalLop(modal, { triggerEl });
    try {
      await dmTaiCay();
    } catch (err) {
      const cayBox = modal.querySelector(".sp-dm-cay");
      if (cayBox) {
        const pt = window.spPhanTichLoiERP(err);
        cayBox.innerHTML = `<div class="sp-canh-bao ${pt.muc === "vang" ? "sp-canh-bao--vang" : "sp-canh-bao--do"}" role="alert"><b>${esc(pt.tieuDe)}</b><span>${esc(pt.thongDiep)}</span></div>`;
      }
    }
  };
})();

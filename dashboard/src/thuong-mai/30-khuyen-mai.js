/* ---------------- WP-CM-07: Tab Danh sách Chương trình Khuyến mãi (`sp-khuyen-mai`) ---------------- */

(function () {
  const NHAN_HIEU_LUC = {
    dang_ap_dung: { nhan: "Đang áp dụng", lop: "tag--chot" },
    chua_bat_dau: { nhan: "Chưa bắt đầu", lop: "tag--duyet" },
    het_han: { nhan: "Hết hạn", lop: "tag--plain" },
    het_luot: { nhan: "Hết lượt sử dụng", lop: "tag--huy" },
    ngung_ap_dung: { nhan: "Tạm dừng", lop: "tag--plain" },
    nhap: { nhan: "Bản nháp", lop: "tag--duyet" },
  };

  const NHAN_PHAM_VI = {
    order: "Toàn đơn hàng",
    item: "Sản phẩm được chọn",
    category: "Danh mục được chọn",
  };

  window.KM_NHAN_PHAM_VI = NHAN_PHAM_VI;

  window.kmSinhIdemKey = function kmSinhIdemKey(tienTo) {
    return `${tienTo}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  };

  window.kmSangDatetimeLocal = function kmSangDatetimeLocal(iso) {
    if (!iso) return "";
    const d = new Date(String(iso).replace(" ", "T"));
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 16).replace(" ", "T");
    const vn = new Date(d.getTime() + 7 * 3600 * 1000);
    return vn.toISOString().slice(0, 16);
  };

  window.kmHienThiMocVn = function kmHienThiMocVn(iso) {
    if (!iso) return "Không giới hạn";
    const s = window.kmSangDatetimeLocal(iso);
    const [ngay, gio] = (s || "").split("T");
    const [y, m, d] = (ngay || "").split("-");
    return d && m && y ? `${d}/${m}/${y} ${gio || ""}`.trim() : String(iso);
  };

  window.kmVeMucGiam = function kmVeMucGiam(p) {
    if (p.discount_type === "percent") {
      const tran = Number(p.max_discount_vnd || 0) > 0
        ? `<span class="dh-sub">Tối đa ${esc(vnd0(p.max_discount_vnd))}</span>`
        : '<span class="dh-sub">Không giới hạn mức trần</span>';
      return `<span class="dh-stack"><b>Giảm ${esc(num(p.discount_value))}%</b>${tran}</span>`;
    }
    return `<span class="dh-stack"><b>Giảm ${esc(vnd0(p.discount_value))}</b><span class="dh-sub">Số tiền cố định</span></span>`;
  };

  window.kmVeHinhThuc = function kmVeHinhThuc(p) {
    const pv = NHAN_PHAM_VI[p.discount_scope] || p.discount_scope;
    if (p.policy_type === "voucher") {
      return `<span class="dh-stack">
        <span><span class="tag tag--duyet">Mã giảm giá</span> <code class="sp-code">${esc(p.voucher_code || "")}</code></span>
        <span class="dh-sub">${esc(pv)}</span>
      </span>`;
    }
    return `<span class="dh-stack">
      <span><span class="tag tag--auto">Tự động áp dụng</span></span>
      <span class="dh-sub">${esc(pv)}</span>
    </span>`;
  };

  window.kmVeLuotDung = function kmVeLuotDung(p) {
    const daDung = Number(p.used_count || 0);
    const gioiHan = Number(p.max_total_uses || 0);
    const moiKhach = Number(p.max_per_customer || 0);
    const chinh = gioiHan > 0 ? `${num(daDung)} / ${num(gioiHan)}` : `${num(daDung)} lượt`;
    const phu = moiKhach > 0 ? `Tối đa ${num(moiKhach)} lượt/khách` : "Không giới hạn lượt";
    return `<span class="dh-stack"><b>${esc(chinh)}</b><span class="dh-sub">${esc(phu)}</span></span>`;
  };

  window.kmVeTrangThai = function kmVeTrangThai(p) {
    const tt = NHAN_HIEU_LUC[p.trang_thai_hieu_luc] || { nhan: p.trang_thai_hieu_luc || "—", lop: "tag--plain" };
    const phu = p.dang_bat ? "Đang bật" : (p.trang_thai_quan_tri === "draft" ? "Chưa phát hành" : "Đang tạm dừng");
    return `<span class="dh-stack"><span class="tag ${tt.lop}">${esc(tt.nhan)}</span><span class="dh-sub">${esc(phu)}</span></span>`;
  };

  let dongModalKmHienTai = null;
  window.kmDongNganKhuyenMai = function kmDongNganKhuyenMai() {
    if (typeof dongModalKmHienTai === "function") dongModalKmHienTai(false);
  };

  window.GAN_TAB["sp-khuyen-mai"] = function ganTabKhuyenMai(cho) {
    const kmState = {
      q: "",
      boLoc: {},
      page: 1,
      pageSize: 20,
      policies: [],
      total: 0,
      dangTai: false,
      loiTai: null,
      sanSangGhi: true,
      lyDoKhoaGhi: "",
      boChon: { items: [], item_groups: [] },
      daTaiBoChon: false,
      reqSeq: 0,
      timTimer: null,
      modal: {
        mo: false,
        cheDo: "xem",
        maDangMo: "",
        duLieu: null,
        idemKeyHienTai: "",
        canhBao: null,
        chonItems: new Set(),
        chonGroups: new Set(),
        tuKhoaDoiTuong: "",
        moNangCao: false,
        ketQuaBaoGia: null,
      },
    };

    cho.innerHTML = `
      <div class="dh-bo">
        <section class="panel dh-khung">
          <h2 class="panel__head">Chương trình khuyến mãi</h2>
          <div class="dh-toolbar sp-toolbar">
            <div class="sp-toolbar__trai">
              <input type="search" class="cvx__tim dh-search" maxlength="120"
                placeholder="Tìm theo tên chương trình hoặc mã giảm giá…" aria-label="Tìm chương trình khuyến mãi">
              <div class="nk-loc-wrap">
                <button type="button" class="btn btn--sm nhan-loc__nut sp-nut-loc-icon" aria-expanded="false"
                  aria-label="Bộ lọc khuyến mãi" title="Bộ lọc khuyến mãi">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
                    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" />
                  </svg>
                  <span class="nhan-loc__dem" hidden>0</span>
                </button>
                <div class="nhan-loc__khung nk-loc-pop sp-loc-pop" role="dialog" aria-label="Bộ lọc khuyến mãi" hidden></div>
              </div>
            </div>
            <div class="sp-toolbar__phai">
              <button type="button" class="btn btn--sm btn--primary" data-km-mo-tao="1">+ Tạo khuyến mãi</button>
            </div>
          </div>
          <div class="dh-ds"><p class="empty">Đang tải chương trình khuyến mãi…</p></div>
          <div class="dh-pager" hidden></div>
        </section>
      </div>`;

    const oTim = $(".dh-search", cho);
    const nutLoc = $(".nhan-loc__nut", cho);
    const popLoc = $(".sp-loc-pop", cho);
    const demLoc = $(".nhan-loc__dem", cho);
    const nutMoTao = $("[data-km-mo-tao]", cho);
    const dsEl = $(".dh-ds", cho);
    const pagerEl = $(".dh-pager", cho);

    function capNhatQuyenThanhCongCu() {
      if (!nutMoTao) return;
      nutMoTao.hidden = !coQuyen("khuyen_mai.sua");
      nutMoTao.disabled = !kmState.sanSangGhi;
      if (!kmState.sanSangGhi && kmState.lyDoKhoaGhi) {
        nutMoTao.title = kmState.lyDoKhoaGhi;
      } else {
        nutMoTao.removeAttribute("title");
      }
    }

    const popover = window.spTaoFilterPopover({
      nutEl: nutLoc,
      popEl: popLoc,
      demEl: demLoc,
      layGiaTri: () => kmState.boLoc,
      layNhom: () => [
        {
          key: "trang_thai_hieu_luc",
          label: "Trạng thái hiệu lực",
          options: [
            { value: "dang_ap_dung", label: "Đang áp dụng" },
            { value: "chua_bat_dau", label: "Chưa bắt đầu" },
            { value: "het_han", label: "Hết hạn" },
            { value: "het_luot", label: "Hết lượt sử dụng" },
            { value: "ngung_ap_dung", label: "Tạm dừng" },
            { value: "nhap", label: "Bản nháp" },
          ],
        },
        {
          key: "policy_type",
          label: "Hình thức áp dụng",
          options: [
            { value: "voucher", label: "Mã giảm giá" },
            { value: "auto", label: "Tự động áp dụng" },
          ],
        },
        {
          key: "discount_type",
          label: "Loại giảm giá",
          options: [
            { value: "percent", label: "Phần trăm" },
            { value: "fixed", label: "Số tiền cố định" },
          ],
        },
      ],
      onApply: (moi) => {
        kmState.boLoc = moi;
        kmState.page = 1;
        taiDanhSachKhuyenMai();
      },
    });

    async function damBaoBoChon(batBuoc = false) {
      if (kmState.daTaiBoChon && !batBuoc) return;
      const kq = await api("/khuyen-mai-quan-tri/bo-chon");
      kmState.boChon = { items: kq.items || [], item_groups: kq.item_groups || [] };
      kmState.daTaiBoChon = true;
    }

    function veBang() {
      capNhatQuyenThanhCongCu();
      if (kmState.dangTai && !kmState.policies.length) {
        dsEl.innerHTML = '<p class="empty">Đang tải chương trình khuyến mãi…</p>';
        pagerEl.hidden = true;
        return;
      }
      if (kmState.loiTai) {
        dsEl.innerHTML = window.spVeKhungLoiERP(kmState.loiTai, "data-km-tai-lai");
        pagerEl.hidden = true;
        return;
      }
      if (!kmState.policies.length) {
        dsEl.innerHTML = `<div class="dh-empty"><p class="empty">Chưa có chương trình khuyến mãi nào khớp điều kiện tìm kiếm hiện tại.</p></div>`;
        pagerEl.hidden = true;
        return;
      }

      const dongBang = kmState.policies.map((p) => {
        const dangMo = kmState.modal.mo && kmState.modal.maDangMo === p.policy_code;
        return `<tr class="${dangMo ? "is-on" : ""}">
          <td>
            <b>${esc(p.title || p.policy_code)}</b>
            <div class="dh-sub"><code class="sp-code">${esc(p.policy_code)}</code></div>
          </td>
          <td>${window.kmVeHinhThuc(p)}</td>
          <td>${window.kmVeMucGiam(p)}</td>
          <td>
            <span class="dh-stack">
              <span>Từ: ${esc(window.kmHienThiMocVn(p.valid_from))}</span>
              <span class="dh-sub">Đến: ${esc(window.kmHienThiMocVn(p.valid_upto))}</span>
            </span>
          </td>
          <td>${window.kmVeLuotDung(p)}</td>
          <td>${window.kmVeTrangThai(p)}</td>
          <td><button type="button" class="btn btn--sm btn--ghost" data-km-xem-hang="${esc(p.policy_code)}">Xem chi tiết</button></td>
        </tr>`;
      }).join("");

      const theMobile = kmState.policies.map((p) => `
        <article class="dh-card">
          <div class="dh-card__top">
            <div>
              <b>${esc(p.title || p.policy_code)}</b>
              <div class="dh-sub"><code class="sp-code">${esc(p.policy_code)}</code></div>
            </div>
            ${window.kmVeTrangThai(p)}
          </div>
          <div class="dh-card__mid">
            <div>${window.kmVeHinhThuc(p)}</div>
            <div>${window.kmVeMucGiam(p)} · ${window.kmVeLuotDung(p)}</div>
          </div>
          <div class="dh-card__acts">
            <button type="button" class="btn btn--sm btn--ghost" data-km-xem-hang="${esc(p.policy_code)}">Xem chi tiết</button>
          </div>
        </article>`).join("");

      dsEl.innerHTML = `
        <div class="bang-cuon">
          <table class="bang">
            <thead>
              <tr>
                <th>Tên chương trình</th>
                <th>Hình thức áp dụng</th>
                <th>Mức giảm</th>
                <th>Thời gian hiệu lực</th>
                <th>Lượt sử dụng</th>
                <th>Trạng thái</th>
                <th>Thao tác</th>
              </tr>
            </thead>
            <tbody>${dongBang}</tbody>
          </table>
        </div>
        <div class="dh-cards">${theMobile}</div>`;

      window.spVePhanTrang(pagerEl, {
        page: kmState.page,
        pageSize: kmState.pageSize,
        total: kmState.total,
        attr: "data-km-page",
      });
    }

    async function taiDanhSachKhuyenMai() {
      const seq = ++kmState.reqSeq;
      kmState.dangTai = true;
      kmState.loiTai = null;
      veBang();

      const params = new URLSearchParams();
      if (kmState.q.trim()) params.set("q", kmState.q.trim());
      params.set("page", String(kmState.page));
      params.set("page_size", String(kmState.pageSize));
      for (const k of ["trang_thai_hieu_luc", "policy_type", "discount_type"]) {
        for (const v of (kmState.boLoc[k] || [])) {
          params.append(k, v);
        }
      }

      try {
        const kq = await api(`/khuyen-mai-quan-tri?${params.toString()}`);
        if (seq !== kmState.reqSeq) return;
        kmState.policies = kq.policies || [];
        kmState.total = Number(kq.total || 0);
        kmState.dangTai = false;
        kmState.sanSangGhi = true;
        kmState.lyDoKhoaGhi = "";
        veBang();
      } catch (err) {
        if (seq !== kmState.reqSeq) return;
        const pt = window.spPhanTichLoiERP(err);
        kmState.dangTai = false;
        kmState.policies = [];
        kmState.total = 0;
        kmState.loiTai = pt;
        kmState.sanSangGhi = pt.choPhepGhi;
        kmState.lyDoKhoaGhi = pt.choPhepGhi ? "" : `${pt.tieuDe}: ${pt.huongDan || pt.thongDiep}`;
        veBang();
      }
    }

    const boDieuKhienModal = window.kmKhoiTaoModalKhuyenMai({
      kmState,
      damBaoBoChon,
      veBang,
      taiDanhSachKhuyenMai,
    });
    dongModalKmHienTai = boDieuKhienModal.dongModal;

    oTim?.addEventListener("input", () => {
      clearTimeout(kmState.timTimer);
      kmState.timTimer = setTimeout(() => {
        kmState.q = oTim.value || "";
        kmState.page = 1;
        taiDanhSachKhuyenMai();
      }, 260);
    });

    cho.addEventListener("click", async (e) => {
      const btnTao = e.target.closest("[data-km-mo-tao]");
      if (btnTao && !btnTao.disabled) {
        await boDieuKhienModal.moTaoMoi(btnTao);
        return;
      }
      if (e.target.closest("[data-km-tai-lai]")) {
        taiDanhSachKhuyenMai();
        return;
      }
      const btnPage = e.target.closest("[data-km-page]");
      if (btnPage && !btnPage.disabled) {
        kmState.page = Math.max(1, Number(btnPage.dataset.kmPage || 1));
        taiDanhSachKhuyenMai();
        return;
      }
      const btnXem = e.target.closest("[data-km-xem-hang]");
      if (btnXem) {
        await boDieuKhienModal.moXemKhuyenMai(btnXem.dataset.kmXemHang, null, btnXem);
      }
    });

    cho.addEventListener("tab:hien", () => {
      capNhatQuyenThanhCongCu();
      popover.capNhatHuyHieu(kmState.boLoc);
      taiDanhSachKhuyenMai();
    });

    capNhatQuyenThanhCongCu();
    taiDanhSachKhuyenMai();
  };
})();

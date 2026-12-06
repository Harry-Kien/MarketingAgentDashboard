/* ---------------- WP-CM-07: Tab Danh sách Sản phẩm (`sp-danh-sach`) ---------------- */

(function () {
  const CHUA_GAN_TH = "__NONE__";

  const NHAN_TT_THUONG_MAI = {
    con_hang: { nhan: "Đủ điều kiện giao dịch", lop: "tag--chot" },
    het_hang: { nhan: "Hết hàng", lop: "tag--huy" },
    chua_co_gia: { nhan: "Chưa có giá bán", lop: "tag--duyet" },
    chua_co_bin: { nhan: "Chưa có dữ liệu tồn kho", lop: "tag--plain" },
    dang_khoa_kiem_ke: { nhan: "Đang khóa kiểm kê", lop: "tag--huy" },
    ngung_ban: { nhan: "Ngừng bán", lop: "tag--plain" },
  };

  window.SP_NHAN_TT_THUONG_MAI = NHAN_TT_THUONG_MAI;

  window.spVeGiaBan = function spVeGiaBan(sp) {
    if (!sp.co_gia || sp.gia_ban_vnd == null) {
      return '<span class="tag tag--duyet">Chưa có giá</span>';
    }
    return `<b>${esc(vnd0(sp.gia_ban_vnd))}</b>`;
  };

  window.spVeTonKhaDung = function spVeTonKhaDung(sp) {
    if (sp.hold_active) {
      const phu = sp.co_bin && sp.ton_kha_dung != null
        ? `<span class="dh-sub">Khả dụng: ${esc(num(sp.ton_kha_dung))} ${esc(sp.stock_uom || "")}</span>`
        : "";
      return `<span class="dh-stack"><span class="tag tag--huy">Đang khóa kiểm kê</span>${phu}</span>`;
    }
    if (!sp.co_bin || sp.ton_kha_dung == null) {
      return '<span class="tag tag--plain">Chưa có dữ liệu tồn kho</span>';
    }
    if (Number(sp.ton_kha_dung) <= 0) {
      return `<span class="dh-stack"><span class="tag tag--huy">Hết hàng</span><span class="dh-sub">0 ${esc(sp.stock_uom || "")}</span></span>`;
    }
    return `<span class="dh-stack"><span class="tag tag--chot">Có hàng · ${esc(num(sp.ton_kha_dung))}</span><span class="dh-sub">${esc(sp.stock_uom || "")}</span></span>`;
  };

  window.spVeTrangThaiKinhDoanh = function spVeTrangThaiKinhDoanh(sp) {
    if (sp.trang_thai_kinh_doanh === "ngung_ban") {
      return '<span class="tag tag--plain">Ngừng bán</span>';
    }
    if (sp.san_sang_ban) {
      return `<span class="dh-stack"><span class="tag tag--auto">Đang bán</span><span class="dh-sub">Đủ điều kiện giao dịch</span></span>`;
    }
    const tt = NHAN_TT_THUONG_MAI[sp.trang_thai_thuong_mai] || { nhan: "Chưa đủ điều kiện giao dịch" };
    return `<span class="dh-stack"><span class="tag tag--auto">Đang bán</span><span class="dh-sub">${esc(tt.nhan)}</span></span>`;
  };

  let dongModalSpHienTai = null;
  window.spDongNganSanPham = function spDongNganSanPham() {
    if (typeof dongModalSpHienTai === "function") dongModalSpHienTai(false);
  };

  window.GAN_TAB["sp-danh-sach"] = function ganTabSanPham(cho) {
    const spState = {
      q: "",
      boLoc: {},
      page: 1,
      pageSize: 20,
      items: [],
      total: 0,
      dangTai: false,
      loiTai: null,
      sanSangGhi: true,
      lyDoKhoaGhi: "",
      boChon: { item_groups: [], brands: [], uoms: [] },
      daTaiBoChon: false,
      reqSeq: 0,
      timTimer: null,
      modal: {
        mo: false,
        cheDo: "xem",
        maDangMo: "",
        duLieu: null,
        canhBao: null,
        uomTim: "",
        uomDangMo: false,
        tepAnhTam: null,
        blobUrlTam: "",
      },
    };

    cho.innerHTML = `
      <div class="dh-bo">
        <section class="panel dh-khung">
          <h2 class="panel__head">Danh sách sản phẩm</h2>
          <div class="dh-toolbar sp-toolbar">
            <div class="sp-toolbar__trai">
              <input type="search" class="cvx__tim dh-search" maxlength="120"
                placeholder="Tìm theo mã SKU hoặc tên sản phẩm…" aria-label="Tìm theo mã SKU hoặc tên sản phẩm">
              <div class="nk-loc-wrap">
                <button type="button" class="btn btn--sm nhan-loc__nut sp-nut-loc-icon" aria-expanded="false"
                  aria-label="Bộ lọc sản phẩm" title="Bộ lọc sản phẩm">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
                    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" />
                  </svg>
                  <span class="nhan-loc__dem" hidden>0</span>
                </button>
                <div class="nhan-loc__khung nk-loc-pop sp-loc-pop" role="dialog" aria-label="Bộ lọc sản phẩm" hidden></div>
              </div>
            </div>
            <div class="sp-toolbar__phai">
              <button type="button" class="btn btn--sm" data-sp-mo-dm="1">Quản lý danh mục</button>
              <button type="button" class="btn btn--sm btn--primary" data-sp-mo-them="1">+ Thêm sản phẩm</button>
            </div>
          </div>
          <div class="dh-ds"><p class="empty">Đang tải danh sách sản phẩm…</p></div>
          <div class="dh-pager" hidden></div>
        </section>
      </div>`;

    const oTim = $(".dh-search", cho);
    const nutLoc = $(".nhan-loc__nut", cho);
    const popLoc = $(".sp-loc-pop", cho);
    const demLoc = $(".nhan-loc__dem", cho);
    const nutMoDm = $("[data-sp-mo-dm]", cho);
    const nutMoThem = $("[data-sp-mo-them]", cho);
    const dsEl = $(".dh-ds", cho);
    const pagerEl = $(".dh-pager", cho);

    function capNhatQuyenThanhCongCu() {
      const coSuaSp = coQuyen("san_pham.sua");
      for (const nut of [nutMoThem, nutMoDm]) {
        if (!nut) continue;
        nut.hidden = !coSuaSp;
        nut.disabled = !spState.sanSangGhi;
        if (!spState.sanSangGhi && spState.lyDoKhoaGhi) {
          nut.title = spState.lyDoKhoaGhi;
        } else {
          nut.removeAttribute("title");
        }
      }
    }

    const popover = window.spTaoFilterPopover({
      nutEl: nutLoc,
      popEl: popLoc,
      demEl: demLoc,
      layGiaTri: () => spState.boLoc,
      layNhom: () => {
        const dsDm = (spState.boChon.item_groups || []).map((g) => ({
          value: String(g.name || ""),
          label: String(g.item_group_name || g.name || ""),
        })).filter((x) => x.value);
        const dsTh = [
          { value: CHUA_GAN_TH, label: "Chưa gắn thương hiệu" },
          ...(spState.boChon.brands || []).map((b) => ({
            value: String(b.name || b.brand || ""),
            label: String(b.brand || b.name || ""),
          })).filter((x) => x.value),
        ];
        return [
          {
            key: "trang_thai_kinh_doanh",
            label: "Trạng thái kinh doanh",
            options: [
              { value: "dang_ban", label: "Đang bán" },
              { value: "ngung_ban", label: "Ngừng bán" },
            ],
          },
          {
            key: "tinh_trang_ton",
            label: "Tình trạng tồn kho",
            options: [
              { value: "con_hang", label: "Có hàng" },
              { value: "het_hang", label: "Hết hàng" },
              { value: "chua_co_bin", label: "Chưa có dữ liệu tồn kho" },
              { value: "dang_khoa_kiem_ke", label: "Đang khóa kiểm kê" },
            ],
          },
          {
            key: "tinh_trang_gia",
            label: "Tình trạng giá bán",
            options: [
              { value: "co_gia", label: "Đã có giá bán" },
              { value: "chua_co_gia", label: "Chưa có giá" },
            ],
          },
          { key: "danh_muc", label: "Danh mục", options: dsDm },
          { key: "thuong_hieu", label: "Thương hiệu", options: dsTh },
        ];
      },
      onApply: (moi) => {
        spState.boLoc = moi;
        spState.page = 1;
        taiDanhSachSanPham();
      },
    });

    async function damBaoBoChon(batBuoc = false) {
      if (spState.daTaiBoChon && !batBuoc) return;
      const kq = await api("/san-pham-quan-tri/bo-chon");
      spState.boChon = {
        item_groups: kq.item_groups || [],
        brands: kq.brands || [],
        uoms: kq.uoms || [],
      };
      spState.daTaiBoChon = true;
    }

    function veBang() {
      capNhatQuyenThanhCongCu();
      if (spState.dangTai && !spState.items.length) {
        dsEl.innerHTML = '<p class="empty">Đang tải danh sách sản phẩm…</p>';
        pagerEl.hidden = true;
        return;
      }
      if (spState.loiTai) {
        dsEl.innerHTML = window.spVeKhungLoiERP(spState.loiTai, "data-sp-tai-lai");
        pagerEl.hidden = true;
        return;
      }
      if (!spState.items.length) {
        dsEl.innerHTML = `<div class="dh-empty"><p class="empty">Không có sản phẩm nào khớp điều kiện tìm kiếm và bộ lọc hiện tại.</p></div>`;
        pagerEl.hidden = true;
        return;
      }

      const dongBang = spState.items.map((sp) => {
        const dangMo = spState.modal.mo && spState.modal.maDangMo === sp.item_code;
        const anh = sp.anh_url
          ? `<img class="kho__anh" src="${esc(sp.anh_url)}" alt="${esc(sp.item_name)}" loading="lazy">`
          : `<span class="kho__anh kho__anh--trong" aria-hidden="true">—</span>`;
        const thText = sp.brand ? esc(sp.brand) : "Chưa gắn thương hiệu";
        return `<tr class="${dangMo ? "is-on" : ""}">
          <td>
            <div class="kho-sp">
              ${anh}
              <div>
                <b>${esc(sp.item_name)}</b>
                <div class="dh-sub"><code class="sp-code">${esc(sp.item_code)}</code> · ${thText}</div>
              </div>
            </div>
          </td>
          <td>${esc(sp.item_group || "—")}</td>
          <td class="bang__so">${window.spVeGiaBan(sp)}</td>
          <td>${window.spVeTonKhaDung(sp)}</td>
          <td>${window.spVeTrangThaiKinhDoanh(sp)}</td>
          <td><button type="button" class="btn btn--sm btn--ghost" data-sp-xem-hang="${esc(sp.item_code)}">Xem chi tiết</button></td>
        </tr>`;
      }).join("");

      const theMobile = spState.items.map((sp) => `
        <article class="dh-card">
          <div class="dh-card__top">
            <div>
              <b>${esc(sp.item_name)}</b>
              <div class="dh-sub"><code class="sp-code">${esc(sp.item_code)}</code> · ${esc(sp.item_group || "—")}</div>
            </div>
            ${window.spVeTrangThaiKinhDoanh(sp)}
          </div>
          <div class="dh-card__mid">
            <div><span class="hint">Giá bán:</span> ${window.spVeGiaBan(sp)}</div>
            <div><span class="hint">Tồn khả dụng:</span> ${window.spVeTonKhaDung(sp)}</div>
          </div>
          <div class="dh-card__acts">
            <button type="button" class="btn btn--sm btn--ghost" data-sp-xem-hang="${esc(sp.item_code)}">Xem chi tiết</button>
          </div>
        </article>`).join("");

      dsEl.innerHTML = `
        <div class="bang-cuon">
          <table class="bang">
            <thead>
              <tr>
                <th>Sản phẩm</th>
                <th>Danh mục</th>
                <th class="bang__so">Giá bán hiện hành</th>
                <th>Tồn khả dụng</th>
                <th>Trạng thái kinh doanh</th>
                <th>Thao tác</th>
              </tr>
            </thead>
            <tbody>${dongBang}</tbody>
          </table>
        </div>
        <div class="dh-cards">${theMobile}</div>`;

      window.spVePhanTrang(pagerEl, {
        page: spState.page,
        pageSize: spState.pageSize,
        total: spState.total,
        attr: "data-sp-page",
      });
    }

    async function taiDanhSachSanPham() {
      const seq = ++spState.reqSeq;
      spState.dangTai = true;
      spState.loiTai = null;
      veBang();

      const params = new URLSearchParams();
      if (spState.q.trim()) params.set("q", spState.q.trim());
      params.set("page", String(spState.page));
      params.set("page_size", String(spState.pageSize));
      for (const k of ["danh_muc", "thuong_hieu", "trang_thai_kinh_doanh", "tinh_trang_ton", "tinh_trang_gia"]) {
        for (const v of (spState.boLoc[k] || [])) {
          params.append(k, v);
        }
      }

      try {
        await damBaoBoChon(false);
        const kq = await api(`/san-pham-quan-tri?${params.toString()}`);
        if (seq !== spState.reqSeq) return;
        spState.items = kq.items || [];
        spState.total = Number(kq.total || 0);
        spState.dangTai = false;
        spState.sanSangGhi = true;
        spState.lyDoKhoaGhi = "";
        veBang();
      } catch (err) {
        if (seq !== spState.reqSeq) return;
        const pt = window.spPhanTichLoiERP(err);
        spState.dangTai = false;
        spState.items = [];
        spState.total = 0;
        spState.loiTai = pt;
        spState.sanSangGhi = pt.choPhepGhi;
        spState.lyDoKhoaGhi = pt.choPhepGhi ? "" : `${pt.tieuDe}: ${pt.huongDan || pt.thongDiep}`;
        veBang();
      }
    }

    const boDieuKhienModal = window.spKhoiTaoModalSanPham({
      spState,
      damBaoBoChon,
      veBang,
      taiDanhSachSanPham,
    });
    dongModalSpHienTai = boDieuKhienModal.dongModal;

    oTim?.addEventListener("input", () => {
      clearTimeout(spState.timTimer);
      spState.timTimer = setTimeout(() => {
        spState.q = oTim.value || "";
        spState.page = 1;
        taiDanhSachSanPham();
      }, 260);
    });

    cho.addEventListener("click", async (e) => {
      const btnDm = e.target.closest("[data-sp-mo-dm]");
      if (btnDm && !btnDm.disabled) {
        await window.spMoModalDanhMuc(async (phang) => {
          spState.boChon.item_groups = phang || [];
          spState.daTaiBoChon = true;
        }, btnDm);
        return;
      }
      const btnThem = e.target.closest("[data-sp-mo-them]");
      if (btnThem && !btnThem.disabled) {
        await boDieuKhienModal.moThemMoi(btnThem);
        return;
      }
      if (e.target.closest("[data-sp-tai-lai]")) {
        taiDanhSachSanPham();
        return;
      }
      const btnPage = e.target.closest("[data-sp-page]");
      if (btnPage && !btnPage.disabled) {
        spState.page = Math.max(1, Number(btnPage.dataset.spPage || 1));
        taiDanhSachSanPham();
        return;
      }
      const btnXem = e.target.closest("[data-sp-xem-hang]");
      if (btnXem) {
        await boDieuKhienModal.moXemSanPham(btnXem.dataset.spXemHang, null, btnXem);
      }
    });

    cho.addEventListener("tab:hien", () => {
      capNhatQuyenThanhCongCu();
      popover.capNhatHuyHieu(spState.boLoc);
      taiDanhSachSanPham();
    });

    capNhatQuyenThanhCongCu();
    taiDanhSachSanPham();
  };
})();

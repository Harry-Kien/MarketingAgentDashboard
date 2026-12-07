/* ---------------- WP-CM-07: Modal căn giữa Thêm / Xem / Sửa Sản phẩm & Giá bán (Mục 3) ---------------- */

(function () {
  const DUNG_LUONG_ANH_MAX = 5 * 1024 * 1024;
  const DUOI_ANH_HOP_LE = /\.(jpe?g|png|webp)$/i;

  window.spKhoiTaoModalSanPham = function spKhoiTaoModalSanPham({
    spState,
    damBaoBoChon,
    veBang,
    taiDanhSachSanPham,
  }) {
    let modalEl = document.getElementById("spModalSanPham");
    if (!modalEl) {
      modalEl = document.createElement("div");
      modalEl.id = "spModalSanPham";
      modalEl.className = "cong cong--hop sp-modal-hop is-off";
      modalEl.setAttribute("role", "dialog");
      modalEl.setAttribute("aria-modal", "true");
      modalEl.setAttribute("aria-label", "Thông tin sản phẩm");
      document.body.append(modalEl);
    }

    function giaiPhongBlobAnh() {
      if (spState.modal.blobUrlTam) {
        URL.revokeObjectURL(spState.modal.blobUrlTam);
        spState.modal.blobUrlTam = "";
      }
      spState.modal.tepAnhTam = null;
    }

    function dongModal(traFocus = true) {
      if (!spState.modal.mo && modalEl.classList.contains("is-off")) return;
      giaiPhongBlobAnh();
      spState.modal.mo = false;
      spState.modal.maDangMo = "";
      spState.modal.canhBao = null;
      spState.modal.uomDangMo = false;
      spState.modal.uomTim = "";
      window.spDongModalLop(modalEl, traFocus);
      modalEl.innerHTML = "";
      veBang();
    }

    function dongPopUom(traFocus = false) {
      spState.modal.uomDangMo = false;
      const pop = modalEl.querySelector("[data-sp-uom-pop]");
      const nut = modalEl.querySelector("[data-sp-uom-mo]");
      if (pop) pop.hidden = true;
      nut?.setAttribute("aria-expanded", "false");
      if (traFocus && nut) nut.focus();
    }

    function veCanhBaoModal() {
      const cb = spState.modal.canhBao;
      if (!cb || !cb.chu) return "";
      const lop = cb.muc === "do" ? "sp-canh-bao--do" : cb.muc === "xanh" ? "sp-canh-bao--xanh" : "sp-canh-bao--vang";
      const nutDoiSoat = cb.canDoiSoat && spState.modal.maDangMo
        ? `<div><button type="button" class="btn btn--sm btn--primary" data-sp-doi-soat="${esc(spState.modal.maDangMo)}">Kiểm tra lại trạng thái mới nhất</button></div>`
        : "";
      return `<div class="sp-canh-bao ${lop}" role="alert"><span>${esc(cb.chu)}</span>${nutDoiSoat}</div>`;
    }

    function taoOptionsDanhMucHtml(giaTriChon) {
      const dsNhom = spState.boChon.item_groups || [];
      return [
        `<option value=""${!giaTriChon ? " selected" : ""} disabled>Chọn danh mục</option>`,
        ...dsNhom.map((g) => {
          const val = String(g.name || "");
          const nhan = `${g.item_group_name || val}${Number(g.is_group || 0) === 1 ? " (nhóm)" : ""}`;
          return `<option value="${esc(val)}"${val === giaTriChon ? " selected" : ""}>${esc(nhan)}</option>`;
        }),
      ].join("");
    }

    function veDanhSachUomHtml(uomDangChon) {
      const tk = (spState.modal.uomTim || "").trim().toLowerCase();
      const ds = (spState.boChon.uoms || []).filter((u) => {
        const ma = String(u.name || "");
        const ten = String(u.uom_name || ma);
        return !tk || ma.toLowerCase().includes(tk) || ten.toLowerCase().includes(tk);
      });
      if (!ds.length) return '<span class="hint" style="padding:6px 8px">Không tìm thấy đơn vị tính phù hợp</span>';
      return ds.slice(0, 120).map((u) => {
        const val = String(u.name || "");
        const nhan = String(u.uom_name || val);
        const isOn = val === uomDangChon;
        return `<button type="button" class="sp-uom-muc${isOn ? " is-on" : ""}" data-sp-uom-chon="${esc(val)}">
          <span>${esc(nhan)}</span>${nhan !== val ? `<span class="hint">${esc(val)}</span>` : ""}
        </button>`;
      }).join("");
    }

    function capNhatPreviewAnhTrongDom() {
      const hopXem = modalEl.querySelector("[data-sp-anh-preview]");
      const tenEl = modalEl.querySelector("[data-sp-anh-ten]");
      const nutBo = modalEl.querySelector("[data-sp-bo-anh]");
      const nutChon = modalEl.querySelector("[data-sp-chon-anh]");
      if (!hopXem) return;

      const sp = spState.modal.duLieu || {};
      const urlHien = spState.modal.blobUrlTam || sp.anh_url || "";
      if (urlHien) {
        hopXem.classList.add("co-anh");
        hopXem.innerHTML = `<img src="${esc(urlHien)}" alt="${esc(sp.item_name || "Ảnh sản phẩm")}">`;
      } else {
        hopXem.classList.remove("co-anh");
        hopXem.textContent = "Chưa có ảnh";
      }
      if (tenEl) {
        tenEl.textContent = spState.modal.tepAnhTam
          ? `Đã chọn: ${spState.modal.tepAnhTam.name}`
          : "Định dạng JPG, PNG, WEBP · tối đa 5MB";
      }
      if (nutChon) nutChon.textContent = urlHien ? "Đổi hình ảnh" : "Tải ảnh lên";
      if (nutBo) nutBo.hidden = !spState.modal.tepAnhTam;
    }

    function veModal(triggerEl = null) {
      if (!spState.modal.mo) {
        dongModal(false);
        return;
      }
      const cheDo = spState.modal.cheDo;
      const sp = spState.modal.duLieu || {};
      const coSuaSp = coQuyen("san_pham.sua") && spState.sanSangGhi;
      const coSuaGia = coQuyen("gia_ban.sua") && spState.sanSangGhi;

      if (cheDo === "xem") {
        const tt = window.SP_NHAN_TT_THUONG_MAI[sp.trang_thai_thuong_mai] || { nhan: sp.trang_thai_thuong_mai || "—", lop: "tag--plain" };
        const anh = sp.anh_url
          ? `<div class="sp-anh-xem co-anh"><img src="${esc(sp.anh_url)}" alt="${esc(sp.item_name)}"></div>`
          : `<div class="sp-anh-xem">Chưa có ảnh</div>`;
        const ngungBan = sp.trang_thai_kinh_doanh === "ngung_ban";

        modalEl.innerHTML = `
          <div class="cong__form">
            <div class="sp-modal__dau">
              <div>
                <h2 class="sp-modal__tieu-de">${esc(sp.item_name || sp.item_code)}</h2>
                <p class="sp-modal__phu">Mã SKU: <code class="sp-code">${esc(sp.item_code)}</code> · Kho ${esc(sp.warehouse || "—")}</p>
              </div>
              <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-sp-dong-modal="1" aria-label="Đóng hộp thoại">✕</button>
            </div>
            <div class="sp-modal__than">
              ${veCanhBaoModal()}
              <div class="sp-anh-tai">
                ${anh}
                <div class="dh-stack">
                  <div>${window.spVeTrangThaiKinhDoanh(sp)}</div>
                  <div><span class="tag ${tt.lop}">${esc(tt.nhan)}</span></div>
                </div>
              </div>
              <div class="sp-phan-nhom">
                <dl class="sp-dl">
                  <dt>Tên sản phẩm</dt><dd><b>${esc(sp.item_name || "—")}</b></dd>
                  <dt>Mã SKU</dt><dd><code class="sp-code">${esc(sp.item_code)}</code></dd>
                  <dt>Danh mục</dt><dd>${esc(sp.item_group || "—")}</dd>
                  <dt>Thương hiệu</dt><dd>${sp.brand ? esc(sp.brand) : '<span class="hint" style="margin:0">Chưa gắn thương hiệu</span>'}</dd>
                  <dt>Đơn vị tính</dt><dd>${esc(sp.stock_uom || "—")}</dd>
                  <dt>Giá bán hiện hành</dt><dd>${window.spVeGiaBan(sp)}</dd>
                  <dt>Tồn khả dụng</dt><dd>${window.spVeTonKhaDung(sp)}</dd>
                  <dt>Mô tả cơ bản</dt><dd>${sp.description ? esc(sp.description) : '<span class="hint" style="margin:0">Chưa có mô tả</span>'}</dd>
                </dl>
              </div>
            </div>
            <div class="sp-modal__chan sp-modal__chan--hai-ben">
              <div>${coQuyen("kho.doc") ? `<button type="button" class="btn btn--sm btn--ghost" data-sp-sang-kho="${esc(sp.item_code)}">Xem tồn kho chi tiết →</button>` : ""}</div>
              <div class="sp-toolbar__phai">
                ${coSuaSp ? `<button type="button" class="btn btn--sm ${ngungBan ? "btn--go" : "btn--halt"}" data-sp-doi-tt="${ngungBan ? "mo" : "ngung"}">${ngungBan ? "Mở bán lại" : "Ngừng bán"}</button>` : ""}
                ${!coSuaSp && coSuaGia ? `<button type="button" class="btn btn--sm btn--primary" data-sp-gia-rieng="1">${sp.co_gia ? "Cập nhật giá bán" : "Thiết lập giá bán"}</button>` : ""}
                ${coSuaSp ? `<button type="button" class="btn btn--sm btn--primary" data-sp-sua="1">Chỉnh sửa</button>` : ""}
              </div>
            </div>
          </div>`;
      } else if (cheDo === "gia_rieng") {
        modalEl.innerHTML = `
          <form class="cong__form sp-form-gia">
            <div class="sp-modal__dau">
              <div>
                <h2 class="sp-modal__tieu-de">Cập nhật giá bán sản phẩm</h2>
                <p class="sp-modal__phu"><code class="sp-code">${esc(sp.item_code)}</code> · ${esc(sp.item_name || "")}</p>
              </div>
              <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-sp-dong-modal="1" aria-label="Đóng hộp thoại">✕</button>
            </div>
            <div class="sp-modal__than">
              ${veCanhBaoModal()}
              <label class="field">
                <span>Giá bán lẻ (VND) *</span>
                <input type="number" name="gia_ban_vnd" data-sp-focus-dau="1" min="0" step="1" required
                  value="${sp.gia_ban_vnd != null ? esc(String(sp.gia_ban_vnd)) : ""}" placeholder="Ví dụ: 350000">
              </label>
              <p class="hint" style="margin:0">Giá bán được lưu theo số nguyên đồng Việt Nam và áp dụng ngay cho các báo giá mới.</p>
            </div>
            <div class="sp-modal__chan">
              <button type="button" class="btn btn--sm btn--ghost" data-sp-quay-xem="${esc(sp.item_code)}">Xem chi tiết</button>
              <button type="submit" class="btn btn--sm btn--primary">Lưu giá bán</button>
            </div>
          </form>`;
      } else {
        const laThem = cheDo === "them";
        const dsNhomChon = spState.boChon.item_groups || [];
        const dsBrandChon = spState.boChon.brands || [];
        const dsUomChon = spState.boChon.uoms || [];

        const uomHienTai = String(sp.stock_uom || "");
        const uomObj = dsUomChon.find((u) => String(u.name || "") === uomHienTai);
        const uomNhan = uomHienTai ? String(uomObj?.uom_name || uomHienTai) : "Chọn đơn vị tính";
        const nhomMacDinh = sp.item_group || (dsNhomChon.find((g) => Number(g.is_group || 0) === 0)?.name) || "";

        const optBrand = [
          `<option value="">Chưa gắn thương hiệu</option>`,
          ...dsBrandChon.map((b) => {
            const val = String(b.name || b.brand || "");
            return `<option value="${esc(val)}"${val === String(sp.brand || "") ? " selected" : ""}>${esc(b.brand || val)}</option>`;
          }),
        ].join("");

        modalEl.innerHTML = `
          <form class="cong__form sp-form-chinh">
            <div class="sp-modal__dau">
              <div>
                <h2 class="sp-modal__tieu-de">${laThem ? "Thêm sản phẩm mới" : "Chỉnh sửa sản phẩm"}</h2>
                ${!laThem ? `<p class="sp-modal__phu">Mã SKU: <code class="sp-code">${esc(sp.item_code)}</code></p>` : ""}
              </div>
              <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-sp-dong-modal="1" aria-label="Đóng hộp thoại">✕</button>
            </div>
            <div class="sp-modal__than">
              ${veCanhBaoModal()}
              <div class="sp-anh-tai">
                <div class="sp-anh-xem" data-sp-anh-preview="1">Chưa có ảnh</div>
                <div class="sp-anh-tai__noi">
                  <div class="sp-anh-tai__nut-hang">
                    <button type="button" class="btn btn--sm" data-sp-chon-anh="1">Tải ảnh lên</button>
                    <button type="button" class="btn btn--sm btn--ghost" data-sp-bo-anh="1" hidden>Bỏ ảnh vừa chọn</button>
                    <input type="file" name="anh_tep" accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp" hidden>
                  </div>
                  <span class="sp-anh-tai__ten" data-sp-anh-ten="1">Định dạng JPG, PNG, WEBP · tối đa 5MB</span>
                </div>
              </div>

              <label class="field">
                <span>Tên sản phẩm *</span>
                <input name="item_name" data-sp-focus-dau="1" value="${esc(sp.item_name || "")}" required maxlength="255" placeholder="Nhập tên sản phẩm hiển thị với khách hàng">
              </label>

              <div class="sp-luoi-2">
                <label class="field">
                  <span>Mã SKU *</span>
                  <input name="item_code" value="${esc(sp.item_code || "")}" ${laThem ? "required" : "disabled"} maxlength="140" placeholder="Ví dụ: SRM-B5-30ML">
                </label>
                <div class="field sp-uom-boc">
                  <span>Đơn vị tính *</span>
                  <input type="hidden" name="stock_uom" value="${esc(uomHienTai)}">
                  <button type="button" class="sp-uom-nut${uomHienTai ? "" : " is-placeholder"}" data-sp-uom-mo="1" aria-expanded="false" aria-haspopup="listbox">
                    <span data-sp-uom-nhan="1">${esc(uomNhan)}</span>
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>
                  </button>
                  <div class="sp-uom-pop" data-sp-uom-pop="1" hidden>
                    <input type="search" data-sp-uom-tim="1" value="${esc(spState.modal.uomTim)}" placeholder="Tìm nhanh đơn vị tính…">
                    <div class="sp-uom-ds" role="listbox">${veDanhSachUomHtml(uomHienTai)}</div>
                  </div>
                </div>
              </div>

              <div class="sp-luoi-2">
                <label class="field">
                  <span class="sp-nhan-hang">
                    <span>Danh mục *</span>
                    ${coSuaSp ? '<button type="button" class="sp-link-nhanh" data-sp-dm-tu-form="1">+ Quản lý danh mục</button>' : ""}
                  </span>
                  <select name="item_group" required>${taoOptionsDanhMucHtml(nhomMacDinh)}</select>
                </label>
                <label class="field">
                  <span>Thương hiệu</span>
                  <select name="brand">${optBrand}</select>
                </label>
              </div>

              <div class="sp-phan-nhom">
                <div class="sp-luoi-2">
                  <label class="field">
                    <span>Giá bán (VND)</span>
                    <input type="number" name="gia_ban_vnd" min="0" step="1"
                      value="${sp.gia_ban_vnd != null ? esc(String(sp.gia_ban_vnd)) : ""}"
                      ${coSuaGia ? "" : "disabled"}
                      placeholder="${coSuaGia ? "Để trống nếu chưa thiết lập giá" : "Tài khoản chưa có quyền sửa giá"}">
                  </label>
                  <label class="field">
                    <span>Trạng thái kinh doanh</span>
                    <select name="trang_thai_kinh_doanh">
                      <option value="dang_ban"${sp.trang_thai_kinh_doanh !== "ngung_ban" ? " selected" : ""}>Đang bán</option>
                      <option value="ngung_ban"${sp.trang_thai_kinh_doanh === "ngung_ban" ? " selected" : ""}>Ngừng bán</option>
                    </select>
                  </label>
                </div>
                <label class="field">
                  <span>Mô tả cơ bản</span>
                  <textarea name="description" rows="2" maxlength="5000" placeholder="Thông tin quy cách, dung tích hoặc ghi chú ngắn gọn…">${esc(sp.description || "")}</textarea>
                </label>
              </div>
            </div>
            <div class="sp-modal__chan">
              ${!laThem ? `<button type="button" class="btn btn--sm btn--ghost" data-sp-quay-xem="${esc(sp.item_code)}">Hủy</button>` : `<button type="button" class="btn btn--sm btn--ghost" data-sp-dong-modal="1">Hủy</button>`}
              <button type="submit" class="btn btn--sm btn--primary">${laThem ? "Tạo sản phẩm" : "Lưu thay đổi"}</button>
            </div>
          </form>`;
        capNhatPreviewAnhTrongDom();
      }

      if (modalEl.classList.contains("is-off")) {
        window.spMoModalLop(modalEl, {
          triggerEl,
          onClose: () => {
            giaiPhongBlobAnh();
            spState.modal.mo = false;
            spState.modal.maDangMo = "";
            spState.modal.uomDangMo = false;
            veBang();
          },
          truocKhiEscape: () => {
            if (spState.modal.uomDangMo) {
              dongPopUom(true);
              return true;
            }
            return false;
          },
        });
      }
    }

    async function moXemSanPham(ma, canhBao = null, triggerEl = null) {
      giaiPhongBlobAnh();
      spState.modal.mo = true;
      spState.modal.cheDo = "xem";
      spState.modal.maDangMo = ma;
      spState.modal.canhBao = canhBao;
      modalEl.innerHTML = `<div class="cong__form"><div class="sp-modal__than"><p class="empty">Đang tải thông tin ${esc(ma)}…</p></div></div>`;
      if (modalEl.classList.contains("is-off")) {
        window.spMoModalLop(modalEl, { triggerEl, onClose: () => { spState.modal.mo = false; spState.modal.maDangMo = ""; veBang(); } });
      }
      veBang();
      try {
        await damBaoBoChon(false);
        const kq = await api(`/san-pham-quan-tri/${encodeURIComponent(ma)}`);
        spState.modal.duLieu = kq.san_pham;
        veModal();
      } catch (err) {
        const pt = window.spPhanTichLoiERP(err);
        modalEl.innerHTML = `
          <div class="cong__form">
            <div class="sp-modal__dau">
              <h2 class="sp-modal__tieu-de">${esc(pt.tieuDe)}</h2>
              <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-sp-dong-modal="1" aria-label="Đóng">✕</button>
            </div>
            <div class="sp-modal__than">
              <div class="sp-canh-bao ${pt.muc === "vang" ? "sp-canh-bao--vang" : "sp-canh-bao--do"}" role="alert"><span>${esc(pt.thongDiep)}</span></div>
            </div>
          </div>`;
      }
    }

    async function moThemMoi(triggerEl = null) {
      try {
        await damBaoBoChon(false);
      } catch (err) {
        const pt = window.spPhanTichLoiERP(err);
        toast(pt.thongDiep, true);
        return;
      }
      giaiPhongBlobAnh();
      spState.modal = {
        mo: true,
        cheDo: "them",
        maDangMo: "",
        duLieu: { trang_thai_kinh_doanh: "dang_ban", stock_uom: "" },
        canhBao: null,
        uomTim: "",
        uomDangMo: false,
        tepAnhTam: null,
        blobUrlTam: "",
      };
      veBang();
      veModal(triggerEl);
    }

    async function taiAnhNeuCo(maSp) {
      const tep = spState.modal.tepAnhTam;
      if (!tep) return null;
      const fd = new FormData();
      fd.append("file", tep);
      const res = await fetch(`/api/san-pham-quan-tri/${encodeURIComponent(maSp)}/anh`, {
        method: "POST",
        credentials: "same-origin",
        body: fd,
      });
      let body = null;
      try { body = await res.json(); } catch { body = null; }
      if (!res.ok) {
        const ct = body && (body.detail || body);
        const msg = typeof ct === "string" ? ct : (ct?.thong_diep || `Lỗi tải ảnh (${res.status})`);
        throw new Error(msg);
      }
      return body?.san_pham || null;
    }

    function hienLoiTrenFormModal(form, thongDiep, muc = "do") {
      let hop = form.querySelector(".sp-canh-bao");
      if (!hop) {
        hop = document.createElement("div");
        form.querySelector(".sp-modal__than")?.prepend(hop);
      }
      hop.className = `sp-canh-bao ${muc === "vang" ? "sp-canh-bao--vang" : "sp-canh-bao--do"}`;
      hop.setAttribute("role", "alert");
      hop.textContent = thongDiep;
      hop.scrollIntoView({ block: "nearest" });
    }

    if (!modalEl._daGanSuKienSp) {
      modalEl._daGanSuKienSp = true;

      modalEl.addEventListener("mousedown", (e) => {
        if (spState.modal.uomDangMo && !e.target.closest(".sp-uom-boc")) dongPopUom(false);
      });

      modalEl.addEventListener("click", async (e) => {
        if (e.target === modalEl || e.target.closest("[data-sp-dong-modal]")) {
          dongModal(true);
          return;
        }
        const btnQuayXem = e.target.closest("[data-sp-quay-xem]");
        if (btnQuayXem) {
          await moXemSanPham(btnQuayXem.dataset.spQuayXem);
          return;
        }
        if (e.target.closest("[data-sp-sua]")) {
          giaiPhongBlobAnh();
          spState.modal.cheDo = "sua";
          spState.modal.canhBao = null;
          spState.modal.uomDangMo = false;
          spState.modal.uomTim = "";
          veModal();
          return;
        }
        if (e.target.closest("[data-sp-gia-rieng]")) {
          spState.modal.cheDo = "gia_rieng";
          spState.modal.canhBao = null;
          veModal();
          return;
        }
        if (e.target.closest("[data-sp-chon-anh]")) {
          modalEl.querySelector('input[name="anh_tep"]')?.click();
          return;
        }
        if (e.target.closest("[data-sp-bo-anh]")) {
          giaiPhongBlobAnh();
          const inp = modalEl.querySelector('input[name="anh_tep"]');
          if (inp) inp.value = "";
          capNhatPreviewAnhTrongDom();
          return;
        }
        const btnDmForm = e.target.closest("[data-sp-dm-tu-form]");
        if (btnDmForm) {
          await window.spMoModalDanhMuc(async (phang, _cay, tenVuaTao) => {
            spState.boChon.item_groups = phang || [];
            spState.daTaiBoChon = true;
            const selNhom = modalEl.querySelector('select[name="item_group"]');
            if (selNhom) {
              const dangChon = tenVuaTao || selNhom.value || "";
              selNhom.innerHTML = taoOptionsDanhMucHtml(dangChon);
              if (dangChon) selNhom.value = dangChon;
            }
          }, btnDmForm);
          return;
        }
        const btnMoUom = e.target.closest("[data-sp-uom-mo]");
        if (btnMoUom) {
          const pop = modalEl.querySelector("[data-sp-uom-pop]");
          if (!pop) return;
          if (spState.modal.uomDangMo) {
            dongPopUom(false);
          } else {
            spState.modal.uomDangMo = true;
            pop.hidden = false;
            btnMoUom.setAttribute("aria-expanded", "true");
            const oTimUom = pop.querySelector("[data-sp-uom-tim]");
            if (oTimUom) setTimeout(() => oTimUom.focus(), 0);
          }
          return;
        }
        const btnChonUom = e.target.closest("[data-sp-uom-chon]");
        if (btnChonUom) {
          const uomVal = btnChonUom.dataset.spUomChon || "";
          const hid = modalEl.querySelector('input[name="stock_uom"]');
          const nhanEl = modalEl.querySelector("[data-sp-uom-nhan]");
          const nutMo = modalEl.querySelector("[data-sp-uom-mo]");
          const uomObj = (spState.boChon.uoms || []).find((u) => String(u.name || "") === uomVal);
          if (hid) hid.value = uomVal;
          if (nhanEl) nhanEl.textContent = String(uomObj?.uom_name || uomVal || "Chọn đơn vị tính");
          nutMo?.classList.toggle("is-placeholder", !uomVal);
          const dsUomBox = modalEl.querySelector(".sp-uom-ds");
          if (dsUomBox) dsUomBox.innerHTML = veDanhSachUomHtml(uomVal);
          dongPopUom(true);
          return;
        }
        const btnSangKho = e.target.closest("[data-sp-sang-kho]");
        if (btnSangKho) {
          const sku = btnSangKho.dataset.spSangKho;
          dongModal(false);
          if (typeof khoChuyenTab === "function") {
            khoChuyenTab("ton_kho", { lichSu: "none", khongTai: true });
          }
          if (typeof khoState !== "undefined") {
            khoState.q = sku;
            khoState.page = 1;
            const oKho = $("#khoSearch");
            if (oKho) oKho.value = sku;
          }
          doiMan("kho");
          if (typeof window.khoMoChiTietSku === "function") {
            window.khoMoChiTietSku(sku);
          }
          return;
        }
        const btnDoiSoat = e.target.closest("[data-sp-doi-soat]");
        if (btnDoiSoat) {
          const sku = btnDoiSoat.dataset.spDoiSoat;
          await moXemSanPham(sku, { muc: "xanh", chu: "Đã cập nhật lại trạng thái mới nhất của sản phẩm." });
          await taiDanhSachSanPham();
          return;
        }
        const btnDoiTt = e.target.closest("[data-sp-doi-tt]");
        if (btnDoiTt && spState.modal.duLieu) {
          const sp = spState.modal.duLieu;
          const sangNgung = btnDoiTt.dataset.spDoiTt === "ngung";
          const xacNhan = await hoiHop({
            tieu_de: sangNgung ? `Ngừng bán ${sp.item_code}?` : `Mở bán lại ${sp.item_code}?`,
            phu: sp.item_name || "",
            anh_huong: sangNgung
              ? [
                  "Sản phẩm chuyển sang trạng thái Ngừng bán.",
                  "Các đơn hàng mới sẽ không thể chọn sản phẩm này cho tới khi mở bán lại.",
                ]
              : [
                  "Sản phẩm chuyển sang trạng thái Đang bán.",
                  "Sản phẩm cần có đủ giá bán và tồn kho khả dụng để lên đơn.",
                ],
            nut: sangNgung ? "Xác nhận ngừng bán" : "Xác nhận mở bán lại",
            nguy_hiem: sangNgung,
          });
          if (!xacNhan) return;
          try {
            const kq = await api(`/san-pham-quan-tri/${encodeURIComponent(sp.item_code)}/trang-thai-ban`, {
              method: "POST",
              body: JSON.stringify({ ngung_ban: sangNgung }),
            });
            spState.modal.duLieu = kq.san_pham;
            spState.modal.canhBao = null;
            toast(sangNgung ? `Đã ngừng bán ${sp.item_code}.` : `Đã mở bán lại ${sp.item_code}.`);
            veModal();
            await taiDanhSachSanPham();
          } catch (err) {
            const ct = err.chi_tiet || {};
            spState.modal.canhBao = {
              muc: ct.ket_qua_chua_xac_dinh ? "vang" : "do",
              chu: err.message || "Không đổi được trạng thái kinh doanh.",
              canDoiSoat: Boolean(ct.ket_qua_chua_xac_dinh),
            };
            veModal();
          }
        }
      });

      modalEl.addEventListener("input", (e) => {
        if (e.target.matches("[data-sp-uom-tim]")) {
          spState.modal.uomTim = e.target.value || "";
          const uomVal = modalEl.querySelector('input[name="stock_uom"]')?.value || "";
          const dsBox = modalEl.querySelector(".sp-uom-ds");
          if (dsBox) dsBox.innerHTML = veDanhSachUomHtml(uomVal);
        }
      });

      modalEl.addEventListener("change", (e) => {
        if (e.target.name === "anh_tep") {
          const tep = e.target.files && e.target.files[0];
          const form = e.target.closest("form");
          if (!tep) return;
          if (!DUOI_ANH_HOP_LE.test(tep.name || "")) {
            e.target.value = "";
            if (form) hienLoiTrenFormModal(form, "Chỉ hỗ trợ tệp hình ảnh định dạng JPG, PNG hoặc WEBP.");
            return;
          }
          if (tep.size > DUNG_LUONG_ANH_MAX) {
            e.target.value = "";
            if (form) hienLoiTrenFormModal(form, "Dung lượng ảnh vượt quá mức tối đa 5MB.");
            return;
          }
          if (spState.modal.blobUrlTam) URL.revokeObjectURL(spState.modal.blobUrlTam);
          spState.modal.tepAnhTam = tep;
          spState.modal.blobUrlTam = URL.createObjectURL(tep);
          capNhatPreviewAnhTrongDom();
        }
      });

      modalEl.addEventListener("submit", async (e) => {
        e.preventDefault();
        const form = e.target;
        const nutSub = form.querySelector('button[type="submit"]');

        if (form.classList.contains("sp-form-gia")) {
          const sku = spState.modal.maDangMo;
          const giaRaw = (form.querySelector('input[name="gia_ban_vnd"]')?.value || "").trim();
          if (nutSub) nutSub.disabled = true;
          try {
            const kq = await api(`/san-pham-quan-tri/${encodeURIComponent(sku)}/gia`, {
              method: "PUT",
              body: JSON.stringify({ gia_ban_vnd: giaRaw }),
            });
            spState.modal.duLieu = kq.san_pham;
            spState.modal.cheDo = "xem";
            spState.modal.canhBao = null;
            toast(`Đã cập nhật giá bán ${vnd0(kq.gia_ban_vnd)} cho ${sku}.`);
            veModal();
            await taiDanhSachSanPham();
          } catch (err) {
            const ct = err.chi_tiet || {};
            if (ct.ket_qua_chua_xac_dinh) {
              spState.modal.canhBao = { muc: "vang", chu: err.message, canDoiSoat: true };
              veModal();
              return;
            }
            hienLoiTrenFormModal(form, err.message || "Không lưu được giá bán.");
          } finally {
            if (nutSub && form.isConnected) nutSub.disabled = false;
          }
          return;
        }

        if (!form.classList.contains("sp-form-chinh")) return;
        const laThem = spState.modal.cheDo === "them";
        const coSuaGia = coQuyen("gia_ban.sua");
        const sku = laThem
          ? (form.querySelector('input[name="item_code"]')?.value || "").trim()
          : spState.modal.maDangMo;
        const tenSp = (form.querySelector('input[name="item_name"]')?.value || "").trim();
        const nhomSp = (form.querySelector('select[name="item_group"]')?.value || "").trim();
        const uomSp = (form.querySelector('input[name="stock_uom"]')?.value || "").trim();
        const brandSp = (form.querySelector('select[name="brand"]')?.value || "").trim();
        const moTaSp = (form.querySelector('textarea[name="description"]')?.value || "").trim();
        const ttKd = form.querySelector('select[name="trang_thai_kinh_doanh"]')?.value || "dang_ban";
        const ngungBan = ttKd === "ngung_ban";
        const oGia = form.querySelector('input[name="gia_ban_vnd"]');
        const giaChuoi = coSuaGia && oGia ? oGia.value.trim() : "";

        if (!tenSp || !sku || !nhomSp || !uomSp) {
          hienLoiTrenFormModal(form, "Vui lòng điền đầy đủ Tên sản phẩm, Mã SKU, Đơn vị tính và Danh mục.");
          return;
        }
        if (giaChuoi !== "" && (!/^\d+$/.test(giaChuoi) || Number(giaChuoi) < 0)) {
          hienLoiTrenFormModal(form, "Giá bán (VND) phải là số nguyên không âm.");
          return;
        }

        if (nutSub) nutSub.disabled = true;
        try {
          let kq;
          if (laThem) {
            const payload = {
              item_code: sku,
              item_name: tenSp,
              item_group: nhomSp,
              stock_uom: uomSp,
              brand: brandSp,
              description: moTaSp,
              ngung_ban: ngungBan,
            };
            if (coSuaGia && giaChuoi !== "") payload.gia_ban_vnd = Number(giaChuoi);
            kq = await api("/san-pham-quan-tri", { method: "POST", body: JSON.stringify(payload) });
          } else {
            const spCu = spState.modal.duLieu || {};
            const payload = {
              item_name: tenSp,
              item_group: nhomSp,
              stock_uom: uomSp,
              brand: brandSp,
              description: moTaSp,
              ngung_ban: ngungBan,
              expected_modified: spCu.modified || null,
            };
            const giaCu = spCu.co_gia && spCu.gia_ban_vnd != null ? String(spCu.gia_ban_vnd) : "";
            if (coSuaGia && giaChuoi !== "" && giaChuoi !== giaCu) {
              payload.cap_nhat_gia = true;
              payload.gia_ban_vnd = Number(giaChuoi);
            }
            kq = await api(`/san-pham-quan-tri/${encodeURIComponent(sku)}`, { method: "PUT", body: JSON.stringify(payload) });
          }

          const maDaLuu = kq.item_code || kq.san_pham?.item_code || sku;
          if (kq.partial_success) {
            giaiPhongBlobAnh();
            spState.modal.maDangMo = maDaLuu;
            spState.modal.duLieu = kq.san_pham || { item_code: maDaLuu, item_name: tenSp, gia_ban_vnd: giaChuoi ? Number(giaChuoi) : null };
            spState.modal.cheDo = "gia_rieng";
            spState.modal.canhBao = {
              muc: "vang",
              chu: kq.thong_diep || "Đã lưu thông tin sản phẩm nhưng bước lưu giá bán chưa hoàn tất. Bạn có thể lưu lại giá bán ngay bên dưới.",
              canDoiSoat: Boolean(kq.loi_gia?.ket_qua_chua_xac_dinh),
            };
            veModal();
            await taiDanhSachSanPham();
            return;
          }

          let spSauCung = kq.san_pham;
          let canhBaoAnh = null;
          if (spState.modal.tepAnhTam) {
            try {
              const spCoAnh = await taiAnhNeuCo(maDaLuu);
              if (spCoAnh) spSauCung = spCoAnh;
              giaiPhongBlobAnh();
            } catch (errAnh) {
              canhBaoAnh = { muc: "vang", chu: `Đã lưu sản phẩm ${maDaLuu}, nhưng tải ảnh chưa thành công: ${errAnh.message}` };
            }
          }

          spState.modal.maDangMo = maDaLuu;
          spState.modal.duLieu = spSauCung;
          spState.modal.cheDo = canhBaoAnh ? "sua" : "xem";
          spState.modal.canhBao = canhBaoAnh;
          toast(laThem ? `Đã tạo sản phẩm ${maDaLuu}.` : `Đã cập nhật sản phẩm ${maDaLuu}.`);
          veModal();
          await taiDanhSachSanPham();
        } catch (err) {
          const ct = err.chi_tiet || {};
          if (ct.ket_qua_chua_xac_dinh) {
            spState.modal.maDangMo = sku;
            spState.modal.canhBao = { muc: "vang", chu: err.message, canDoiSoat: true };
            hienLoiTrenFormModal(form, err.message, "vang");
            return;
          }
          hienLoiTrenFormModal(form, err.message || "Không thể lưu thông tin sản phẩm.");
        } finally {
          if (nutSub && form.isConnected) nutSub.disabled = false;
        }
      });
    }

    return { dongModal, moXemSanPham, moThemMoi };
  };
})();
